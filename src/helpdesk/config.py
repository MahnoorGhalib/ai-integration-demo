"""Settings from environment variables (or a .env file).

The five AI features are switched on and off one by one. With every switch off (or AI_ENABLED=false),
the helpdesk is exactly the app it was before AI was added.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv is optional
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

REPO_ROOT = Path(__file__).resolve().parents[2]
FEATURES = ("autotag", "reply", "summary", "search", "digest")


def _env(name: str, default: str):
    return field(default_factory=lambda: os.getenv(name, default))


def _flag(name: str, default: str = "true"):
    return field(default_factory=lambda: os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on"))


def _number(name: str, default: str, kind=float):
    return field(default_factory=lambda: kind(os.getenv(name, default)))


@dataclass
class Settings:
    db_path: str = _env("DB_PATH", str(REPO_ROOT / "data" / "helpdesk.db"))
    company: str = _env("COMPANY_NAME", "Nordwind Outdoor")

    # --- AI switches: the master switch, then one per feature ---
    ai_enabled: bool = _flag("AI_ENABLED")
    ai_autotag: bool = _flag("AI_AUTOTAG")
    ai_reply: bool = _flag("AI_REPLY_SUGGESTIONS")
    ai_summary: bool = _flag("AI_SUMMARY")
    ai_search: bool = _flag("AI_SEMANTIC_SEARCH")
    ai_digest: bool = _flag("AI_DIGEST")

    # --- model ---
    provider: str = _env("LLM_PROVIDER", "demo")  # demo | gemini | ollama | openai
    gemini_model: str = _env("GEMINI_MODEL", "gemini-2.5-flash")
    ollama_model: str = _env("OLLAMA_MODEL", "llama3.1:8b")
    ollama_url: str = _env("OLLAMA_BASE_URL", "http://localhost:11434")
    openai_model: str = _env("OPENAI_MODEL", "gpt-4o-mini")
    embedding_model: str = _env("EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")

    # --- reliability, cost, privacy ---
    timeout_seconds: float = _number("AI_TIMEOUT_SECONDS", "10")
    retries: int = _number("AI_RETRIES", "2", int)
    retry_backoff: float = _number("AI_RETRY_BACKOFF_SECONDS", "0.5")
    cache_ttl_hours: float = _number("AI_CACHE_TTL_HOURS", "24")
    price_input_per_1m: float = _number("AI_PRICE_INPUT_PER_1M", "0.15")    # USD per 1M input tokens
    price_output_per_1m: float = _number("AI_PRICE_OUTPUT_PER_1M", "0.60")  # USD per 1M output tokens
    mask_personal_data: bool = _flag("AI_MASK_PERSONAL_DATA")
    prompt_versions: str = _env("AI_PROMPT_VERSIONS", "")  # e.g. "reply=v2,autotag=v1"; default: latest

    def feature_on(self, feature: str) -> bool:
        if feature not in FEATURES:
            raise ValueError(f"unknown AI feature: {feature}")
        return self.ai_enabled and getattr(self, f"ai_{feature}")

    def prompt_version(self, feature: str) -> str | None:
        for part in self.prompt_versions.split(","):
            if "=" in part:
                name, version = (s.strip() for s in part.split("=", 1))
                if name == feature:
                    return version
        return None

    @property
    def model_name(self) -> str:
        return {"gemini": self.gemini_model, "ollama": self.ollama_model, "openai": self.openai_model}.get(
            self.provider.lower(), "demo-rules")
