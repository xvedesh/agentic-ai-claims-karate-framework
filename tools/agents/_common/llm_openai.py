"""OpenAI Chat Completions adapter, also used for OpenAI-compatible local servers
(Ollama, LM Studio). Optional extra: ``pip install -e "./tools[openai]"``."""

from __future__ import annotations

import time
from typing import Any

from .llm import ChatResult, LLMConfig


def chat_json(cfg: LLMConfig, system: str, user: str, schema: dict[str, Any],
              max_tokens: int) -> ChatResult:
    from openai import OpenAI  # lazy: optional dependency

    # No hidden SDK retries: they would not count against --max-calls.
    client = OpenAI(api_key=cfg.api_key or "not-needed-for-local", base_url=cfg.base_url,
                    max_retries=0)
    started = time.perf_counter()
    # json_object mode only guarantees valid JSON; the schema is enforced by the gate.
    response = client.chat.completions.create(
        model=cfg.model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0,
        response_format={"type": "json_object"},
        max_tokens=max_tokens,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    choice = response.choices[0]
    usage = response.usage
    return ChatResult(
        text=choice.message.content or "",
        provider=cfg.provider,
        model=cfg.model,
        served_by=response.model,
        stop_reason=choice.finish_reason,
        latency_ms=latency_ms,
        input_tokens=getattr(usage, "prompt_tokens", None),
        output_tokens=getattr(usage, "completion_tokens", None),
        notes={"temperature": 0, "response_format": "json_object"},
    )
