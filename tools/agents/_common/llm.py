"""Provider-agnostic LLM adapter.

Default: disabled. The framework runs fully offline without keys.

Activation:
    LLM_ENABLED=true
    LLM_PROVIDER=openai|anthropic|local

Provider-specific env (only the relevant ones are read):
    OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL
    ANTHROPIC_API_KEY, ANTHROPIC_BASE_URL, ANTHROPIC_MODEL
    LOCAL_BASE_URL          (e.g. http://localhost:11434/v1 for Ollama
                             or http://localhost:1234/v1 for LM Studio)
    LOCAL_MODEL

Callers check ``is_llm_enabled()`` first. ``chat_json`` makes one live call
through the configured provider's official SDK (imported lazily), so the
offline demo and CI need neither an SDK nor a key. Used by the claims
review eval's opt-in live lane (``tools/claims_review``).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Optional


def is_llm_enabled() -> bool:
    return os.getenv("LLM_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


def configured_provider() -> Optional[str]:
    return os.getenv("LLM_PROVIDER", "openai").strip().lower() or None


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    api_key: Optional[str]
    base_url: Optional[str]
    model: Optional[str]


def load_config() -> Optional[LLMConfig]:
    if not is_llm_enabled():
        return None
    provider = configured_provider() or "openai"
    if provider == "openai":
        return LLMConfig(
            provider="openai",
            api_key=os.getenv("OPENAI_API_KEY"),
            base_url=os.getenv("OPENAI_BASE_URL"),
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        )
    if provider == "anthropic":
        return LLMConfig(
            provider="anthropic",
            api_key=os.getenv("ANTHROPIC_API_KEY"),
            base_url=os.getenv("ANTHROPIC_BASE_URL"),
            model=os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5"),
        )
    if provider == "local":
        return LLMConfig(
            provider="local",
            api_key=None,
            base_url=os.getenv("LOCAL_BASE_URL", "http://localhost:11434/v1"),
            model=os.getenv("LOCAL_MODEL", "llama3.1"),
        )
    return None


class LLMDisabled(RuntimeError):
    """Raised when a live call is attempted without LLM_ENABLED=true."""


class LLMRefusal(RuntimeError):
    """The provider declined the request (recorded as a failed case, never retried)."""


@dataclass(frozen=True)
class ChatResult:
    text: str
    provider: str
    model: Optional[str]
    served_by: Optional[str]
    stop_reason: Optional[str]
    latency_ms: int
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    notes: dict = field(default_factory=dict)


def chat_json(system: str, user: str, schema: dict[str, Any], max_tokens: int = 8000) -> ChatResult:
    """One live call that must return a JSON object. Opt-in: requires LLM_ENABLED=true.

    The provider SDK is imported lazily, so offline runs need neither the SDK nor a key.
    """
    cfg = load_config()
    if cfg is None:
        raise LLMDisabled("LLM_ENABLED is not true; live calls are opt-in")
    if cfg.provider == "anthropic":
        from . import llm_anthropic

        return llm_anthropic.chat_json(cfg, system, user, schema, max_tokens)
    if cfg.provider in {"openai", "local"}:
        from . import llm_openai

        return llm_openai.chat_json(cfg, system, user, schema, max_tokens)
    raise LLMDisabled(f"unknown LLM_PROVIDER {cfg.provider!r}")


def chat(prompt: str, system: str = "") -> str:  # pragma: no cover - not used by the offline demo
    """Plain-text call kept for the older agents' interface."""
    return chat_json(system or "Reply with a JSON object.", prompt, {"type": "object"}).text
