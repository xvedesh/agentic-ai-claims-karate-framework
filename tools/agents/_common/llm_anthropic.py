"""Anthropic Messages API adapter (optional extra: ``pip install -e "./tools[anthropic]"``).

Credentials: the SDK reads ANTHROPIC_API_KEY, or a profile created with
``ant auth login``. Nothing here runs unless LLM_ENABLED=true and the caller
asked for a live run.
"""

from __future__ import annotations

import os
import time
from typing import Any

from .llm import ChatResult, LLMConfig, LLMRefusal

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def chat_json(cfg: LLMConfig, system: str, user: str, schema: dict[str, Any],
              max_tokens: int) -> ChatResult:
    import anthropic  # lazy: optional dependency

    # The SDK retries failed requests twice by default. Those requests would not count against
    # --max-calls, so retries are off: one reviewer call is one request.
    options: dict[str, Any] = {"max_retries": 0}
    if cfg.base_url:
        options["base_url"] = cfg.base_url
    client = anthropic.Anthropic(**options)
    effort = os.getenv("ANTHROPIC_EFFORT", "medium")
    started = time.perf_counter()
    # Claude Opus 5.5: thinking is always on (no `thinking` parameter), depth is set by effort,
    # and the JSON schema constrains the final text block. On a policy refusal the server
    # re-runs the request on a fallback model it picks ("default").
    response = client.beta.messages.create(
        model=cfg.model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        betas=[FALLBACK_BETA],
        fallbacks="default",
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    if response.stop_reason == "refusal":
        category = getattr(getattr(response, "stop_details", None), "category", None)
        raise LLMRefusal(f"model declined (category={category})")
    text = next((b.text for b in response.content if b.type == "text"), "")
    fallback_ran = any(getattr(it, "type", "") == "fallback_message"
                       for it in (getattr(response.usage, "iterations", None) or []))
    return ChatResult(
        text=text,
        provider="anthropic",
        model=cfg.model,
        served_by=response.model,
        stop_reason=response.stop_reason,
        latency_ms=latency_ms,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
        notes={"effort": effort, "fallbacks": "default", "fallback_ran": fallback_ran},
    )
