from __future__ import annotations

import time
from dataclasses import replace

import pytest

from helpdesk.ai import AIService
from helpdesk.ai.demo import DemoLLM
from helpdesk.config import Settings
from helpdesk.db import Database
from helpdesk.seed import seed


class SpyLLM:
    """Wraps another LLM and records every prompt it was sent."""

    def __init__(self, inner=None):
        self.inner = inner or DemoLLM()
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.inner.complete(system, user)


class SlowLLM:
    def __init__(self, seconds: float):
        self.seconds = seconds
        self.calls = 0

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        time.sleep(self.seconds)
        return DemoLLM().complete(system, user)


class BrokenLLM:
    def __init__(self, fail_times: int = 10**6, error: Exception | None = None):
        self.fail_times = fail_times
        self.error = error or ConnectionError("provider unreachable")
        self.calls = 0

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise self.error
        return DemoLLM().complete(system, user)


class UsageLLM:
    """A provider that reports its own token usage."""

    def complete_with_usage(self, system: str, user: str):
        return DemoLLM().complete(system, user), {"input_tokens": 1000, "output_tokens": 500}

    def complete(self, system: str, user: str) -> str:
        return self.complete_with_usage(system, user)[0]


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(db_path=str(tmp_path / "helpdesk.db"), provider="demo", ai_enabled=True, ai_autotag=True,
                    ai_reply=True, ai_summary=True, ai_search=True, ai_digest=True, timeout_seconds=5, retries=2,
                    retry_backoff=0, cache_ttl_hours=24, price_input_per_1m=0.15, price_output_per_1m=0.60,
                    mask_personal_data=True, prompt_versions="")


@pytest.fixture
def db(settings) -> Database:
    return seed(settings.db_path)


def make_ai(settings: Settings, db: Database, llm=None, **overrides) -> AIService:
    return AIService(replace(settings, **overrides), db, llm or DemoLLM(), sleep=lambda s: None)


@pytest.fixture
def ai(settings, db) -> AIService:
    return make_ai(settings, db)
