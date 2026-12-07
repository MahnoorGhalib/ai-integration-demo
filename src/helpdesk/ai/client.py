"""The AI client: the one place where a language model is called. Every call gets, in this order:

    1. personal data masked (names, e-mails, phone numbers, IBANs) - restored in the answer afterwards
    2. a cache lookup (key = feature + prompt version + provider + model + masked prompt)
    3. a time limit per attempt, and retries with exponential back-off
    4. token and cost logging per feature (reported by the provider, or estimated at ~4 characters per token)
    5. AIUnavailable when every attempt failed: the calling feature then falls back, so the app never breaks
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import datetime

from ..config import Settings
from ..db import Database
from .llm import LLM
from .masking import Masker

_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="ai-call")


class AIUnavailable(RuntimeError):
    """The model didn't answer in time or failed on every attempt."""


@dataclass
class AIResponse:
    text: str
    cached: bool
    attempts: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    masked_items: int


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 4))


class AIClient:
    def __init__(self, llm: LLM, settings: Settings, db: Database, sleep=time.sleep):
        self.llm = llm
        self.settings = settings
        self.db = db
        self.sleep = sleep
        self._lock = threading.Lock()

    # ---------- public ----------
    def complete(self, feature: str, prompt_version: str, system: str, user: str,
                 masker: Masker | None = None, use_cache: bool = True) -> AIResponse:
        masker = masker or Masker()
        if self.settings.mask_personal_data:
            system, user = masker.mask(system), masker.mask(user)
        masked_items = masker.masked_count if self.settings.mask_personal_data else 0
        key = self._key(feature, prompt_version, system, user)

        if use_cache:
            cached = self._cache_get(key)
            if cached is not None:
                self._log(feature, prompt_version, "cached", 0, 0, 0, False, 0.0, 0, masked_items)
                return AIResponse(masker.unmask(cached), True, 0, 0, 0, 0.0, masked_items)

        attempts, last_error, status = 0, "", "error"
        started = time.monotonic()
        for attempt in range(self.settings.retries + 1):
            attempts += 1
            future = _EXECUTOR.submit(self._call, system, user)
            try:
                text, usage = future.result(timeout=self.settings.timeout_seconds)
                if not text or not text.strip():
                    raise ValueError("empty answer")
            except FutureTimeout:
                future.cancel()  # a running thread can't be killed; its late answer is simply ignored
                last_error, status = f"no answer within {self.settings.timeout_seconds:g} s", "timeout"
            except Exception as err:  # any provider error must become a fallback, never a crash
                last_error, status = f"{type(err).__name__}: {err}"[:300], "error"
            else:
                latency = int((time.monotonic() - started) * 1000)
                estimated = usage is None
                tokens_in = usage["input_tokens"] if usage else estimate_tokens(system + user)
                tokens_out = usage["output_tokens"] if usage else estimate_tokens(text)
                cost = self.cost(tokens_in, tokens_out)
                self._log(feature, prompt_version, "ok", attempts, tokens_in, tokens_out, estimated, cost, latency,
                          masked_items)
                if use_cache:
                    self._cache_put(key, feature, text)
                return AIResponse(masker.unmask(text), False, attempts, tokens_in, tokens_out, cost, masked_items)
            if attempt < self.settings.retries:
                self.sleep(self.settings.retry_backoff * (2 ** attempt))
        latency = int((time.monotonic() - started) * 1000)
        self._log(feature, prompt_version, status, attempts, estimate_tokens(system + user), 0, True,
                  self.cost(estimate_tokens(system + user), 0), latency, masked_items, last_error)
        raise AIUnavailable(f"{feature}: {last_error}")

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return round(tokens_in / 1e6 * self.settings.price_input_per_1m
                     + tokens_out / 1e6 * self.settings.price_output_per_1m, 8)

    def log_non_llm(self, feature: str, model: str, status: str, latency_ms: int, error: str | None = None) -> None:
        """For AI work that isn't an LLM call (embeddings), so the admin page shows it too."""
        self._write_usage(feature, "local", model, None, status, 1, 0, 0, False, 0.0, latency_ms, 0, error)

    # ---------- internals ----------
    def _call(self, system: str, user: str) -> tuple[str, dict | None]:
        if hasattr(self.llm, "complete_with_usage"):
            return self.llm.complete_with_usage(system, user)
        return self.llm.complete(system, user), None

    def _key(self, feature: str, version: str, system: str, user: str) -> str:
        raw = json.dumps([feature, version, self.settings.provider, self.settings.model_name, system, user])
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _cache_get(self, key: str) -> str | None:
        row = self.db.one("SELECT response, created_at FROM ai_cache WHERE key = ?", (key,))
        if not row:
            return None
        if time.time() - row["created_at"] > self.settings.cache_ttl_hours * 3600:
            self.db.execute("DELETE FROM ai_cache WHERE key = ?", (key,))
            return None
        self.db.execute("UPDATE ai_cache SET hits = hits + 1 WHERE key = ?", (key,))
        return row["response"]

    def _cache_put(self, key: str, feature: str, text: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO ai_cache (key, feature, response, created_at) VALUES (?, ?, ?, ?)",
                        (key, feature, text, time.time()))

    def _log(self, feature, version, status, attempts, tokens_in, tokens_out, estimated, cost, latency, masked,
             error=None) -> None:
        self._write_usage(feature, self.settings.provider, self.settings.model_name, version, status, attempts,
                          tokens_in, tokens_out, estimated, cost, latency, masked, error)

    def _write_usage(self, feature, provider, model, version, status, attempts, tokens_in, tokens_out, estimated,
                     cost, latency, masked, error) -> None:
        with self._lock:
            self.db.execute(
                "INSERT INTO ai_usage (created_at, feature, provider, model, prompt_version, status, attempts, "
                "input_tokens, output_tokens, tokens_estimated, cost_usd, latency_ms, masked_items, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), feature, provider, model, version, status, attempts,
                 tokens_in, tokens_out, int(estimated), cost, latency, masked, error))
