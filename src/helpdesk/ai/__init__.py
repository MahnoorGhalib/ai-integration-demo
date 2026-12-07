"""The AI layer of the helpdesk. The rest of the app uses ONLY this class: AIService.

    ai = AIService(settings, db)
    ai.tag_ticket(42)        -> {"category": "shipping", "priority": "high", "sentiment": "angry", ...} or None
    ai.suggest_reply(42)     -> {"draft": "...", ...} or None        (a draft: nothing is ever sent from here)
    ai.summarize(42)         -> {"summary": "...", ...} or None
    ai.similar(42)           -> {"method": "fastembed" | "keyword-tfidf", "results": [...]} or None
    ai.digest("2026-11-30")  -> {"text": "...", "source": "ai" | "fallback", ...} or None

Every method returns None when its feature is switched off, and never raises: if the model times out or fails,
it falls back (no tags, no draft, a plain digest, keyword search) and the error is logged for the admin page.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from datetime import datetime

import numpy as np
from pydantic import BaseModel, ValidationError, field_validator

from ..config import Settings
from ..db import Database
from ..service import CATEGORIES, PRIORITIES, Helpdesk, NotFound
from .client import AIClient, AIUnavailable
from .embeddings import Embedder, FastEmbedder, KeywordIndex, cosine_top, fastembed_available
from .llm import LLM, build_llm, parse_json
from .masking import Masker
from .prompts import load_prompt

__all__ = ["AIService", "AIUnavailable"]

SENTIMENTS = ["positive", "neutral", "negative", "angry"]
LANGUAGE_NAMES = {"en": "English", "de": "German"}
LONG_THREAD_MESSAGES = 3
LONG_THREAD_CHARS = 600


class Tags(BaseModel):
    category: str
    priority: str
    sentiment: str

    @field_validator("category")
    @classmethod
    def known_category(cls, v: str) -> str:
        v = v.strip().lower().replace(" ", "_")
        return v if v in CATEGORIES else "other"

    @field_validator("priority")
    @classmethod
    def known_priority(cls, v: str) -> str:
        if v.strip().lower() not in PRIORITIES:
            raise ValueError(f"priority must be one of {PRIORITIES}")
        return v.strip().lower()

    @field_validator("sentiment")
    @classmethod
    def known_sentiment(cls, v: str) -> str:
        if v.strip().lower() not in SENTIMENTS:
            raise ValueError(f"sentiment must be one of {SENTIMENTS}")
        return v.strip().lower()


class AIService:
    def __init__(self, settings: Settings, db: Database, llm: LLM | None = None, embedder: Embedder | None = None,
                 sleep=time.sleep):
        self.settings = settings
        self.db = db
        self.desk = Helpdesk(db)
        self._llm = llm
        self._embedder = embedder
        self._embedder_failed = False
        self._sleep = sleep
        self._client: AIClient | None = None

    # ---------- plumbing ----------
    @property
    def client(self) -> AIClient:
        if self._client is None:
            self._client = AIClient(self._llm or build_llm(self.settings), self.settings, self.db, self._sleep)
        return self._client

    def enabled(self, feature: str) -> bool:
        return self.settings.feature_on(feature)

    def features(self) -> dict[str, bool]:
        from ..config import FEATURES

        return {f: self.enabled(f) for f in FEATURES}

    def _prompt(self, feature: str):
        return load_prompt(feature, self.settings.prompt_version(feature))

    def _log_failure(self, feature: str, err: Exception) -> None:
        if not isinstance(err, AIUnavailable):  # AIUnavailable is already logged by the client
            self.client._log(feature, None, "error", 0, 0, 0, True, 0.0, 0, 0, f"{type(err).__name__}: {err}"[:300])

    # ---------- 1. auto-tagging ----------
    def tag_ticket(self, ticket_id: int, force: bool = False) -> dict | None:
        if not self.enabled("autotag"):
            return None
        existing = self.db.one("SELECT * FROM ai_ticket_tags WHERE ticket_id = ?", (ticket_id,))
        if existing and not force:
            return existing
        try:
            ticket = self.desk.get_ticket(ticket_id)
            prompt = self._prompt("autotag")
            first = ticket["messages"][0]["body"] if ticket["messages"] else ""
            system, user = prompt.render(categories=" | ".join(CATEGORIES), subject=ticket["subject"], message=first)
            answer = self.client.complete("autotag", prompt.version, system, user,
                                          Masker.for_customer(ticket["customer"]))
            tags = Tags.model_validate(parse_json(answer.text, {}))
        except NotFound:
            raise
        except (AIUnavailable, ValidationError, Exception) as err:  # any failure -> fallback, never a crash
            self._log_failure("autotag", err)
            return None  # fallback: the ticket simply stays untagged until an agent (or a retry) tags it
        row = {"ticket_id": ticket_id, **tags.model_dump(), "source": "ai", "prompt_version": prompt.version,
               "created_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
        self.db.execute("INSERT OR REPLACE INTO ai_ticket_tags VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (ticket_id, row["category"], row["priority"], row["sentiment"], "ai", prompt.version,
                         row["created_at"]))
        return row

    def tags_for(self, ticket_ids: list[int]) -> dict[int, dict]:
        if not ticket_ids or not self.enabled("autotag"):
            return {}
        marks = ",".join("?" * len(ticket_ids))
        rows = self.db.query(f"SELECT * FROM ai_ticket_tags WHERE ticket_id IN ({marks})", tuple(ticket_ids))
        return {r["ticket_id"]: r for r in rows}

    def backfill_tags(self, limit: int = 100) -> int:
        """Tag tickets that have no AI tags yet (for example, the ones from before AI was switched on)."""
        if not self.enabled("autotag"):
            return 0
        ids = [r["id"] for r in self.db.query(
            "SELECT id FROM tickets WHERE id NOT IN (SELECT ticket_id FROM ai_ticket_tags) ORDER BY id LIMIT ?",
            (limit,))]
        return sum(self.tag_ticket(i) is not None for i in ids)

    # ---------- 2. reply suggestions ----------
    def suggest_reply(self, ticket_id: int, agent: str = "") -> dict | None:
        """A DRAFT for the agent to edit. This method never writes a message and never sends anything."""
        if not self.enabled("reply"):
            return None
        ticket = self.desk.get_ticket(ticket_id)
        try:
            prompt = self._prompt("reply")
            tags = self.db.one("SELECT category FROM ai_ticket_tags WHERE ticket_id = ?", (ticket_id,))
            category = ticket["category"] or (tags or {}).get("category") or "unknown"
            language = ticket["customer"]["language"]
            orders = "\n".join(
                f"- number={o['number']} | status={o['status']} | items={o['items']} | carrier={o['carrier'] or '-'}"
                f" | tracking={o['tracking'] or '-'} | ordered={o['ordered_at'][:10]}"
                for o in ([ticket["order"]] if ticket["order"] else []) +
                [o for o in ticket["orders"] if o != ticket["order"]][:3]) or "- none"
            system, user = prompt.render(company=self.settings.company, language=language,
                                         language_name=LANGUAGE_NAMES.get(language, "English"), category=category,
                                         orders=orders, thread=self.desk.thread_text(ticket))
            answer = self.client.complete("reply", prompt.version, system, user,
                                          Masker.for_customer(ticket["customer"]))
        except (AIUnavailable, Exception) as err:  # any failure -> fallback, never a crash
            self._log_failure("reply", err)
            return None
        draft = answer.text.replace("[AGENT_NAME]", agent.strip() or f"{self.settings.company} Support")
        return {"ticket_id": ticket_id, "draft": draft, "prompt_version": prompt.version, "cached": answer.cached,
                "used_orders": [o["number"] for o in ticket["orders"][:4]], "sent": False}

    # ---------- 3. ticket summary ----------
    def needs_summary(self, ticket: dict) -> bool:
        return (len(ticket["messages"]) >= LONG_THREAD_MESSAGES
                or sum(len(m["body"]) for m in ticket["messages"]) >= LONG_THREAD_CHARS)

    def summarize(self, ticket_id: int, force: bool = False) -> dict | None:
        if not self.enabled("summary"):
            return None
        ticket = self.desk.get_ticket(ticket_id)
        if not force and not self.needs_summary(ticket):
            return {"ticket_id": ticket_id, "summary": None, "reason": "short thread"}
        try:
            prompt = self._prompt("summary")
            system, user = prompt.render(subject=ticket["subject"], status=ticket["status"],
                                         count=len(ticket["messages"]), thread=self.desk.thread_text(ticket))
            answer = self.client.complete("summary", prompt.version, system, user,
                                          Masker.for_customer(ticket["customer"]))
        except (AIUnavailable, Exception) as err:  # any failure -> fallback, never a crash
            self._log_failure("summary", err)
            return None
        line = " ".join(answer.text.split())
        return {"ticket_id": ticket_id, "summary": line, "prompt_version": prompt.version, "cached": answer.cached}

    # ---------- 4. semantic search ----------
    def _docs(self) -> dict[int, str]:
        rows = self.db.query("SELECT t.id, t.subject, (SELECT body FROM messages m WHERE m.ticket_id = t.id "
                             "ORDER BY m.created_at, m.id LIMIT 1) AS body FROM tickets t")
        return {r["id"]: f"{r['subject']}. {r['body'] or ''}" for r in rows}

    def _get_embedder(self) -> Embedder | None:
        if self._embedder is None and not self._embedder_failed and fastembed_available():
            try:
                self._embedder = FastEmbedder(self.settings.embedding_model)
            except Exception as err:  # e.g. the model download is blocked
                self._embedder_failed = True
                self.client.log_non_llm("search", self.settings.embedding_model, "error", 0, str(err)[:300])
        return self._embedder

    def _vectors(self, embedder: Embedder, docs: dict[int, str]) -> tuple[list[int], np.ndarray]:
        stored = {r["ticket_id"]: np.frombuffer(r["vector"], dtype=np.float32)
                  for r in self.db.query("SELECT ticket_id, vector FROM ai_embeddings WHERE model = ?",
                                         (embedder.name,))}
        missing = [i for i in docs if i not in stored]
        if missing:
            vectors = embedder.embed([docs[i] for i in missing])
            with self.db.connect() as con:
                con.executemany("INSERT OR REPLACE INTO ai_embeddings VALUES (?, ?, ?)",
                                [(i, embedder.name, v.astype(np.float32).tobytes())
                                 for i, v in zip(missing, vectors, strict=True)])
            stored.update({i: v for i, v in zip(missing, vectors, strict=True)})
        ids = list(docs)
        return ids, np.vstack([stored[i] for i in ids])

    def _rank(self, text: str, k: int, exclude: int | None) -> tuple[str, list[tuple[int, float]]]:
        docs = self._docs()
        embedder = self._get_embedder()
        started = time.monotonic()
        if embedder is not None:
            try:
                ids, matrix = self._vectors(embedder, docs)
                query = embedder.embed([text])[0]
                ranked = cosine_top(query, matrix, ids, k, exclude)
                self.client.log_non_llm("search", embedder.name, "ok", int((time.monotonic() - started) * 1000))
                return embedder.name, ranked
            except Exception as err:  # embedding failed: use the keyword fallback
                self.client.log_non_llm("search", embedder.name, "error", 0, f"{type(err).__name__}: {err}"[:300])
        index = KeywordIndex(docs)
        ranked = index.search(text, k, exclude)
        self.client.log_non_llm("search", index.name, "fallback" if embedder is not None else "ok",
                                int((time.monotonic() - started) * 1000))
        return index.name, ranked

    def _results(self, ranked: list[tuple[int, float]]) -> list[dict]:
        out = []
        for ticket_id, score in ranked:
            row = self.db.one("SELECT t.id, t.subject, t.status, t.category, c.name AS customer FROM tickets t "
                              "JOIN customers c ON c.id = t.customer_id WHERE t.id = ?", (ticket_id,))
            if row:
                out.append({**row, "score": round(score, 3)})
        return out

    def similar(self, ticket_id: int, k: int = 5) -> dict | None:
        if not self.enabled("search"):
            return None
        ticket = self.desk.get_ticket(ticket_id)
        text = f"{ticket['subject']}. {ticket['messages'][0]['body'] if ticket['messages'] else ''}"
        method, ranked = self._rank(text, k, exclude=ticket_id)
        return {"ticket_id": ticket_id, "method": method, "results": self._results(ranked)}

    def search(self, query: str, k: int = 10) -> dict | None:
        if not self.enabled("search"):
            return None
        method, ranked = self._rank(query, k, exclude=None)
        return {"query": query, "method": method, "results": self._results(ranked)}

    # ---------- 5. daily digest ----------
    def digest_data(self, day: str | None = None) -> dict:
        """The figures, computed in code (never by the model)."""
        day = day or (self.db.one("SELECT MAX(substr(created_at, 1, 10)) AS d FROM tickets") or {}).get("d") or \
            datetime.now().strftime("%Y-%m-%d")
        new = self.db.query("SELECT t.*, c.name AS customer FROM tickets t JOIN customers c ON c.id = t.customer_id "
                            "WHERE substr(t.created_at, 1, 10) = ?", (day,))
        if self.enabled("autotag"):
            for t in new:
                self.tag_ticket(t["id"])
        tags = {r["ticket_id"]: r for r in self.db.query("SELECT * FROM ai_ticket_tags")}
        categories = Counter(t["category"] or tags.get(t["id"], {}).get("category") or "untagged" for t in new)
        totals = self.desk.counts()
        angry = [{"ticket": t["id"], "customer": t["customer"], "subject": t["subject"]}
                 for t in self.db.query("SELECT t.*, c.name AS customer FROM tickets t JOIN customers c "
                                        "ON c.id = t.customer_id WHERE t.status != 'closed' ORDER BY t.id")
                 if tags.get(t["id"], {}).get("sentiment") == "angry"]
        return {"date": day,
                "counts": {"new": len(new), "open": totals.get("open", 0), "pending": totals.get("pending", 0),
                           "closed": totals.get("closed", 0)},
                "top_issues": [{"category": c, "count": n} for c, n in categories.most_common(5)],
                "angry_customers": angry}

    def digest(self, day: str | None = None) -> dict | None:
        if not self.enabled("digest"):
            return None
        data = self.digest_data(day)
        try:
            prompt = self._prompt("digest")
            system, user = prompt.render(company=self.settings.company, date=data["date"],
                                         data=json.dumps(data, ensure_ascii=False, indent=1))
            masker = Masker()
            for a in data["angry_customers"]:  # customer names in the figures are masked too
                masker.add_known(f"[CUSTOMER_{a['ticket']}]", a["customer"])
            answer = self.client.complete("digest", prompt.version, system, user, masker)
            return {"date": data["date"], "text": answer.text, "source": "ai", "data": data,
                    "prompt_version": prompt.version}
        except (AIUnavailable, Exception) as err:  # any failure -> fallback, never a crash
            self._log_failure("digest", err)
            return {"date": data["date"], "text": plain_digest(data, self.settings.company), "source": "fallback",
                    "data": data}

    # ---------- admin ----------
    def usage_report(self) -> dict:
        per_feature = self.db.query(
            "SELECT feature, COUNT(*) AS calls, SUM(status = 'ok') AS ok, SUM(status = 'cached') AS cached, "
            "SUM(status IN ('error', 'timeout')) AS errors, SUM(status = 'fallback') AS fallbacks, "
            "SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens, "
            "ROUND(SUM(cost_usd), 6) AS cost_usd, ROUND(AVG(CASE WHEN status = 'ok' THEN latency_ms END)) AS avg_ms, "
            "SUM(masked_items) AS masked_items, MAX(tokens_estimated) AS estimated "
            "FROM ai_usage GROUP BY feature ORDER BY feature")
        totals = self.db.one("SELECT COUNT(*) AS calls, COALESCE(ROUND(SUM(cost_usd), 6), 0) AS cost_usd, "
                             "COALESCE(SUM(input_tokens + output_tokens), 0) AS tokens, "
                             "COALESCE(SUM(status = 'cached'), 0) AS cached, "
                             "COALESCE(SUM(status IN ('error', 'timeout')), 0) AS errors FROM ai_usage")
        errors = self.db.query("SELECT created_at, feature, status, attempts, error FROM ai_usage "
                               "WHERE status IN ('error', 'timeout') ORDER BY id DESC LIMIT 20")
        cache = self.db.one("SELECT COUNT(*) AS entries, COALESCE(SUM(hits), 0) AS hits FROM ai_cache")
        return {"provider": self.settings.provider, "model": self.settings.model_name, "features": self.features(),
                "prices_per_1m": {"input": self.settings.price_input_per_1m,
                                  "output": self.settings.price_output_per_1m},
                "prompt_versions": {f: self._safe_version(f) for f in ("autotag", "reply", "summary", "digest")},
                "totals": totals, "per_feature": per_feature, "recent_errors": errors, "cache": cache,
                "masking": self.settings.mask_personal_data}

    def _safe_version(self, feature: str) -> str:
        try:
            return self._prompt(feature).version
        except (FileNotFoundError, ValueError) as err:
            return f"error: {err}"


def plain_digest(data: dict, company: str) -> str:
    """The digest without a model: the same figures as a plain text."""
    counts = data["counts"]
    lines = [f"Subject: {company} support digest for {data['date']}", "",
             f"New: {counts['new']}  Open: {counts['open']}  Pending: {counts['pending']}  Closed: {counts['closed']}",
             "", "Top issues:"]
    lines += [f"- {t['category'].replace('_', ' ')}: {t['count']}" for t in data["top_issues"]] or ["- none"]
    lines += ["", "Angry customers:"]
    lines += [f"- #{a['ticket']} {a['customer']}: {a['subject']}" for a in data["angry_customers"]] or ["- none"]
    return "\n".join(lines)
