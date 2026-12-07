"""One tiny interface for every LLM: complete(system, user) -> str.

Gemini (free tier), Ollama (local, free), OpenAI or the offline DemoLLM all fit behind it. Providers that know
their token usage also offer complete_with_usage(), which the AI client prefers for cost logging.
Only ai/client.py calls this module; the rest of the app never talks to a model directly.
"""

from __future__ import annotations

from typing import Protocol

from ..config import Settings


class LLM(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class LangChainLLM:
    def __init__(self, chat_model):
        self.chat_model = chat_model

    def complete_with_usage(self, system: str, user: str) -> tuple[str, dict | None]:
        from langchain_core.messages import HumanMessage, SystemMessage

        reply = self.chat_model.invoke([SystemMessage(system), HumanMessage(user)])
        content = reply.content
        if isinstance(content, list):  # Gemini can return content parts
            content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
        usage = getattr(reply, "usage_metadata", None) or None
        if usage:
            usage = {"input_tokens": int(usage.get("input_tokens", 0)),
                     "output_tokens": int(usage.get("output_tokens", 0))}
        return content.strip(), usage

    def complete(self, system: str, user: str) -> str:
        return self.complete_with_usage(system, user)[0]


def build_llm(settings: Settings) -> LLM:
    provider = settings.provider.lower()
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return LangChainLLM(ChatGoogleGenerativeAI(model=settings.gemini_model, temperature=0))
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return LangChainLLM(ChatOllama(model=settings.ollama_model, base_url=settings.ollama_url, temperature=0))
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return LangChainLLM(ChatOpenAI(model=settings.openai_model, temperature=0))
    if provider == "demo":
        from .demo import DemoLLM

        return DemoLLM()
    raise ValueError(f"Unknown LLM_PROVIDER '{settings.provider}'. Use demo, gemini, ollama or openai.")


def parse_json(text: str, default):
    """LLMs often wrap JSON in ```json fences or add chatter. Pull out the JSON part."""
    import json
    import re

    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    match = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
    if not match:
        return default
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return default
