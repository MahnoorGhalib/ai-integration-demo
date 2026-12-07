"""The AI layer: every feature on and off, failures and fallbacks, caching, masking, cost logging, prompts."""

from __future__ import annotations

import re
import sqlite3
import time

import numpy as np
import pytest

from helpdesk.ai import AIService
from helpdesk.ai.client import AIUnavailable, estimate_tokens
from helpdesk.ai.demo import DemoLLM, classify
from helpdesk.ai.embeddings import KeywordIndex, cosine_top
from helpdesk.ai.masking import Masker
from helpdesk.ai.prompts import load_prompt, versions
from helpdesk.config import FEATURES
from tests.conftest import BrokenLLM, SlowLLM, SpyLLM, UsageLLM, make_ai

ANGRY_SHIPPING = 56   # German, "Das ist jetzt das DRITTE Mal ..."
LONG_THREAD = 7       # 5 messages
SHORT_NEW = 46        # German shipping question, untriaged


def outbox_and_messages(db) -> tuple[int, int]:
    return (db.one("SELECT COUNT(*) AS n FROM outbox")["n"], db.one("SELECT COUNT(*) AS n FROM messages")["n"])


def run_every_feature(ai: AIService):
    return {
        "autotag": ai.tag_ticket(SHORT_NEW),
        "reply": ai.suggest_reply(SHORT_NEW, "Sam"),
        "summary": ai.summarize(LONG_THREAD),
        "search": ai.similar(SHORT_NEW),
        "digest": ai.digest(),
    }


# ---------- every feature on and off ----------
def test_all_features_on(ai):
    results = run_every_feature(ai)
    assert results["autotag"]["category"] == "shipping"
    assert results["reply"]["draft"].startswith("Hallo ") and results["reply"]["sent"] is False
    assert "NW-" in results["summary"]["summary"]
    assert results["search"]["results"] and results["search"]["method"] == "keyword-tfidf"
    assert results["digest"]["source"] == "ai" and "Top issues" in results["digest"]["text"]


@pytest.mark.parametrize("feature", FEATURES)
def test_each_feature_can_be_switched_off_alone(settings, db, feature):
    ai = make_ai(settings, db, **{f"ai_{feature}": False})
    results = run_every_feature(ai)
    assert results[feature] is None
    assert all(results[f] is not None for f in FEATURES if f != feature)
    assert ai.features()[feature] is False


def test_master_switch_turns_everything_off(settings, db):
    spy = SpyLLM()
    ai = make_ai(settings, db, spy, ai_enabled=False)
    assert all(v is None for v in run_every_feature(ai).values())
    assert ai.search("broken zip") is None and ai.tags_for([1, 2]) == {} and ai.backfill_tags() == 0
    assert spy.calls == [] and db.query("SELECT * FROM ai_usage") == []


def test_unknown_feature_name_is_an_error(settings):
    with pytest.raises(ValueError):
        settings.feature_on("telepathy")


# ---------- the app keeps working when the AI fails ----------
def test_timeout_falls_back_and_is_logged(settings, db):
    slow = SlowLLM(0.5)
    ai = make_ai(settings, db, slow, timeout_seconds=0.05, retries=1)
    started = time.monotonic()
    results = run_every_feature(ai)
    assert time.monotonic() - started < 3   # never waits for the slow model
    assert results["autotag"] is None and results["reply"] is None and results["summary"] is None
    assert results["digest"]["source"] == "fallback" and "Top issues" in results["digest"]["text"]
    assert results["search"]["results"]    # search is local: unaffected
    logged = db.query("SELECT status, attempts FROM ai_usage WHERE feature = 'autotag'")
    assert logged and logged[0] == {"status": "timeout", "attempts": 2}


def test_errors_are_retried_then_fall_back(settings, db):
    broken = BrokenLLM()
    ai = make_ai(settings, db, broken, retries=2)
    assert ai.tag_ticket(SHORT_NEW) is None
    assert broken.calls == 3                # 1 try + 2 retries
    error = db.one("SELECT * FROM ai_usage WHERE status = 'error'")
    assert error["attempts"] == 3 and "ConnectionError" in error["error"]
    assert ai.usage_report()["recent_errors"][0]["feature"] == "autotag"


def test_retry_recovers_from_a_short_outage(settings, db):
    flaky = BrokenLLM(fail_times=1)
    sleeps = []
    ai = AIService(settings, db, flaky, sleep=sleeps.append)
    tags = ai.tag_ticket(SHORT_NEW)
    assert tags["category"] == "shipping" and flaky.calls == 2
    assert sleeps == [settings.retry_backoff]
    assert db.one("SELECT status, attempts FROM ai_usage")["attempts"] == 2


def test_backoff_grows_exponentially(settings, db):
    sleeps = []
    ai = AIService(settings.__class__(**{**settings.__dict__, "retry_backoff": 0.5, "retries": 3}), db,
                   BrokenLLM(), sleep=sleeps.append)
    ai.tag_ticket(SHORT_NEW)
    assert sleeps == [0.5, 1.0, 2.0]


class _Answers:
    def __init__(self, text):
        self.text = text

    def complete(self, system, user):
        return self.text


@pytest.mark.parametrize("answer", ["", "not json at all", '{"category": "shipping", "priority": "whenever"}',
                                    '{"category": "shipping", "priority": "high", "sentiment": "furious"}'])
def test_bad_model_output_never_breaks_tagging(settings, db, answer):
    ai = make_ai(settings, db, _Answers(answer))
    assert ai.tag_ticket(SHORT_NEW) is None
    assert db.one("SELECT COUNT(*) AS n FROM ai_ticket_tags")["n"] == 0


def test_unknown_category_becomes_other(settings, db):
    ai = make_ai(settings, db, _Answers('{"category": "spaceships", "priority": "low", "sentiment": "neutral"}'))
    assert ai.tag_ticket(SHORT_NEW)["category"] == "other"


def test_client_raises_unavailable(settings, db):
    ai = make_ai(settings, db, BrokenLLM(), retries=0)
    with pytest.raises(AIUnavailable):
        ai.client.complete("autotag", "v1", "TASK: ticket_tagging", "SUBJECT: x\nMESSAGE:\ny")


# ---------- caching ----------
def test_same_request_is_answered_from_the_cache(settings, db):
    spy = SpyLLM()
    ai = make_ai(settings, db, spy)
    first = ai.suggest_reply(SHORT_NEW, "Sam")
    second = ai.suggest_reply(SHORT_NEW, "Sam")
    assert len(spy.calls) == 1 and first["draft"] == second["draft"]
    assert first["cached"] is False and second["cached"] is True
    statuses = [r["status"] for r in db.query("SELECT status FROM ai_usage WHERE feature = 'reply' ORDER BY id")]
    assert statuses == ["ok", "cached"]
    cached_row = db.query("SELECT * FROM ai_usage WHERE status = 'cached'")[0]
    assert cached_row["cost_usd"] == 0 and cached_row["input_tokens"] == 0
    assert db.one("SELECT hits FROM ai_cache")["hits"] == 1


def test_cache_expires(settings, db):
    spy = SpyLLM()
    ai = make_ai(settings, db, spy, cache_ttl_hours=1)
    ai.summarize(LONG_THREAD)
    db.execute("UPDATE ai_cache SET created_at = created_at - 7200")
    ai.summarize(LONG_THREAD)
    assert len(spy.calls) == 2


def test_cache_key_includes_the_prompt_version_and_the_input(settings, db):
    spy = SpyLLM()
    make_ai(settings, db, spy).suggest_reply(SHORT_NEW)
    make_ai(settings, db, spy, prompt_versions="reply=v1").suggest_reply(SHORT_NEW)   # other prompt version
    make_ai(settings, db, spy).suggest_reply(SHORT_NEW + 1)                           # other ticket
    assert len(spy.calls) == 3


def test_new_customer_message_is_not_served_from_the_cache(settings, db, ai):
    first = ai.summarize(LONG_THREAD)
    db.execute("INSERT INTO messages (ticket_id, author_type, author, body, created_at) VALUES "
               "(?, 'customer', 'x', 'Please call me back about the refund instead.', '2026-12-01 10:00')",
               (LONG_THREAD,))
    second = ai.summarize(LONG_THREAD)
    assert second["cached"] is False and first["summary"] != second["summary"]


# ---------- personal-data masking ----------
def test_masker_replaces_and_restores_personal_data():
    customer = {"name": "Anna Birkholz", "email": "anna.birkholz1@example.com", "phone": "+49 0000 123456"}
    masker = Masker.for_customer(customer)
    text = ("Hi, I'm Anna Birkholz (Anna). Call +49 0000 123456 or +44 0000 555 123, mail anna.birkholz1@example.com "
            "or other.person@example.org. IBAN DE00 0000 0000 0000 0000 00. Order NW-10411 on 2026-11-30 12:00, "
            "tracking DH1234567890, total 219.00, 12.11.2026.")
    masked = masker.mask(text)
    for secret in ["Anna", "Birkholz", "0000 123456", "555 123", "@example", "DE00"]:
        assert secret not in masked
    for kept in ["NW-10411", "2026-11-30 12:00", "DH1234567890", "219.00", "12.11.2026"]:
        assert kept in masked
    assert "[CUSTOMER_NAME]" in masked and "[EMAIL_2]" in masked and "[IBAN_1]" in masked
    assert masker.unmask(masked) == text and masker.masked_count == 7  # name, first name, 2 phones, 2 e-mails, IBAN


def test_no_personal_data_reaches_the_model(settings, db):
    spy = SpyLLM()
    ai = make_ai(settings, db, spy)
    run_every_feature(ai)
    ai.backfill_tags()
    customers = db.query("SELECT name, email, phone FROM customers")
    sent = "\n".join(s + "\n" + u for s, u in spy.calls)
    for c in customers:
        assert c["email"] not in sent and c["phone"] not in sent and c["name"] not in sent
    assert not re.search(r"[\w.]+@example\.com", sent)
    assert "[CUSTOMER_FIRST_NAME]" in sent and "[PHONE_1]" in sent
    assert db.one("SELECT SUM(masked_items) AS n FROM ai_usage")["n"] >= 20


def test_draft_gets_the_real_name_back(settings, db, ai):
    draft = ai.suggest_reply(SHORT_NEW, "Sam")["draft"]
    customer = ai.desk.get_ticket(SHORT_NEW)["customer"]
    assert draft.startswith(f"Hallo {customer['name'].split()[0]},") and draft.rstrip().endswith("Sam")
    assert "[" not in draft


def test_masking_can_be_switched_off(settings, db):
    spy = SpyLLM()
    make_ai(settings, db, spy, mask_personal_data=False).tag_ticket(48)  # this message contains a phone number
    customer = db.one("SELECT c.phone FROM tickets t JOIN customers c ON c.id = t.customer_id WHERE t.id = 48")
    assert customer["phone"] in spy.calls[0][1]


# ---------- cost logging ----------
def test_cost_is_logged_per_feature_with_estimated_tokens(settings, db, ai):
    run_every_feature(ai)
    rows = db.query("SELECT * FROM ai_usage WHERE status = 'ok' AND provider = 'demo'")
    assert {r["feature"] for r in rows} == {"autotag", "reply", "summary", "digest"}
    for r in rows:
        assert r["tokens_estimated"] == 1 and r["input_tokens"] > 0 and r["output_tokens"] > 0
        expected = r["input_tokens"] / 1e6 * 0.15 + r["output_tokens"] / 1e6 * 0.60
        assert r["cost_usd"] == pytest.approx(expected, abs=1e-8)
        assert r["model"] == "demo-rules" and r["prompt_version"]


def test_provider_reported_tokens_are_used(settings, db):
    ai = make_ai(settings, db, UsageLLM())
    ai.tag_ticket(SHORT_NEW)
    row = db.one("SELECT * FROM ai_usage")
    assert (row["input_tokens"], row["output_tokens"], row["tokens_estimated"]) == (1000, 500, 0)
    assert row["cost_usd"] == pytest.approx(1000 / 1e6 * 0.15 + 500 / 1e6 * 0.60)


def test_usage_report(settings, db, ai):
    run_every_feature(ai)
    ai.suggest_reply(SHORT_NEW, "Sam")  # cached
    report = ai.usage_report()
    per = {f["feature"]: f for f in report["per_feature"]}
    assert per["reply"]["calls"] == 2 and per["reply"]["cached"] == 1 and per["reply"]["ok"] == 1
    assert report["totals"]["cost_usd"] > 0 and report["totals"]["tokens"] > 0
    assert report["prompt_versions"] == {"autotag": "v1", "reply": "v2", "summary": "v1", "digest": "v1"}
    assert estimate_tokens("abcd" * 10) == 10


# ---------- versioned prompts ----------
def test_prompt_versions():
    assert versions("reply") == ["v1", "v2"]
    assert load_prompt("reply").version == "v2" and load_prompt("reply", "v1").version == "v1"
    system, user = load_prompt("autotag").render(categories="a | b", subject="S", message="M")
    assert '{"category": "<one of: a | b>"' in system and user.endswith("M")
    with pytest.raises(FileNotFoundError):
        load_prompt("reply", "v9")


def test_pinned_prompt_version_is_used_and_logged(settings, db):
    ai = make_ai(settings, db, prompt_versions="reply=v1")
    assert ai.suggest_reply(SHORT_NEW)["prompt_version"] == "v1"
    assert db.one("SELECT prompt_version FROM ai_usage WHERE feature = 'reply'")["prompt_version"] == "v1"


# ---------- demo model: sensible results for the demo tickets ----------
def test_demo_tags_agree_with_the_support_team(ai, db):
    triaged = db.query("SELECT id, category, priority FROM tickets WHERE category IS NOT NULL")
    assert len(triaged) == 45
    same_category = sum(ai.tag_ticket(t["id"])["category"] == t["category"] for t in triaged)
    same_priority = sum(ai.tag_ticket(t["id"])["priority"] == t["priority"] for t in triaged)
    assert same_category == 45 and same_priority >= 38


def test_demo_detects_angry_customers_in_english_and_german():
    assert classify("This is the THIRD time I'm asking! Completely unacceptable!")["sentiment"] == "angry"
    assert classify("Das ist jetzt das DRITTE Mal! Absolut inakzeptabel!")["sentiment"] == "angry"
    assert classify("Love the gear! Is it waterproof?")["sentiment"] == "positive"
    assert classify("I need it by Saturday, this is unacceptable")["priority"] == "urgent"


def test_every_demo_ticket_gets_tags_and_a_draft(ai, db):
    for t in db.query("SELECT t.id, c.language FROM tickets t JOIN customers c ON c.id = t.customer_id"):
        assert ai.tag_ticket(t["id"]) is not None
        draft = ai.suggest_reply(t["id"], "Sam")["draft"]
        greeting, closing = ("Hallo ", "Viele Grüße") if t["language"] == "de" else ("Hi ", "Best regards")
        assert draft.startswith(greeting) and closing in draft and draft.rstrip().endswith("Sam")
        assert len(draft.split()) > 15 and "[" not in draft


def test_reply_uses_the_order_data(ai):
    ticket = ai.desk.get_ticket(SHORT_NEW)
    draft = ai.suggest_reply(SHORT_NEW, "Sam")["draft"]
    assert ticket["order"]["number"] in draft and ticket["order"]["tracking"] in draft


def test_short_threads_are_not_summarised(ai, db):
    spy = SpyLLM()
    ai = AIService(ai.settings, db, spy)
    assert ai.summarize(SHORT_NEW) == {"ticket_id": SHORT_NEW, "summary": None, "reason": "short thread"}
    assert spy.calls == []


def test_digest_numbers_come_from_code(ai, db):
    data = ai.digest_data("2026-11-30")
    assert data["counts"]["new"] == db.one("SELECT COUNT(*) AS n FROM tickets WHERE created_at LIKE '2026-11-30%'")["n"]
    assert sum(t["count"] for t in data["top_issues"]) == data["counts"]["new"]
    text = ai.digest("2026-11-30")["text"]
    assert f"New: {data['counts']['new']}" in text
    for angry in data["angry_customers"]:
        assert angry["customer"] in text  # masked for the model, restored in the text


# ---------- semantic search ----------
class HashEmbedder:
    name = "test-hash"

    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        out = np.zeros((len(texts), 64), dtype=np.float32)
        for i, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                out[i, hash(word) % 64] += 1
        return out


def test_semantic_search_with_embeddings_and_stored_vectors(settings, db):
    embedder = HashEmbedder()
    ai = AIService(settings, db, DemoLLM(), embedder=embedder)
    first = ai.similar(SHORT_NEW)
    assert first["method"] == "test-hash" and len(first["results"]) == 5
    assert all(r["id"] != SHORT_NEW for r in first["results"])
    assert db.one("SELECT COUNT(*) AS n FROM ai_embeddings")["n"] == 60
    ai.similar(SHORT_NEW)
    assert embedder.calls == 3  # tickets embedded once, then only the query each time


class FailingEmbedder:
    name = "broken-model"

    def embed(self, texts):
        raise RuntimeError("model file missing")


def test_search_falls_back_to_keywords(settings, db):
    ai = AIService(settings, db, DemoLLM(), embedder=FailingEmbedder())
    result = ai.search("tent pole broken zip")
    assert result["method"] == "keyword-tfidf" and result["results"]
    statuses = {r["status"] for r in db.query("SELECT status FROM ai_usage WHERE feature = 'search'")}
    assert statuses == {"error", "fallback"}


def test_keyword_index_and_cosine():
    index = KeywordIndex({1: "broken zip on the jacket", 2: "refund for my return", 3: "zip broken again"})
    assert [i for i, _ in index.search("the zip is broken")] == [1, 3] or [i for i, _ in index.search(
        "the zip is broken")] == [3, 1]
    assert index.search("nothing matches here") == []
    top = cosine_top(np.array([1.0, 0.0]), np.array([[1.0, 0.0], [0.0, 1.0], [0.7, 0.7]]), [1, 2, 3], k=2)
    assert [i for i, _ in top] == [1, 3]


def test_ai_tables_are_separate_from_the_helpdesk(db):
    tables = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"ai_ticket_tags", "ai_cache", "ai_usage", "ai_embeddings"} <= tables
    with pytest.raises(sqlite3.OperationalError):
        db.query("SELECT sentiment FROM tickets")  # the original table wasn't changed
