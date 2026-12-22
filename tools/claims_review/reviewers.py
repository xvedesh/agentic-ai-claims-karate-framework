"""Reviewers turn a packet's reviewer view into a raw ReviewResult.

* ``DeterministicReviewer`` - a template baseline. No model.
* ``ReplayReviewer``        - replays recorded outputs from a JSONL file
                              (seeded bad explanations, or recorded live runs).
* ``LiveReviewer``          - opt-in model call through tools/agents/_common/llm.py.

A reviewer returns raw output (dict or JSON string). Only the gate decides
whether it is right.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Protocol

from tools.agents._common import llm

from .models import REVIEW_RESULT_JSON_SCHEMA, ReviewPacket
from .prompt import PROMPT_VERSION, SYSTEM_PROMPT, build_user_prompt

PAYMENT_SNIPPET = {
    "PAID": None,  # decided from winningAction below
    "DENIED": "POLICY.payment.DENY",
    "ADJUSTED": "POLICY.payment.ADJUST",
}


@dataclass
class ReviewOutput:
    raw: Any
    provenance: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


class Reviewer(Protocol):
    kind: str

    def review(self, case_id: str, packet: ReviewPacket) -> Optional[ReviewOutput]: ...


def _money(x: float) -> str:
    return f"${x:,.2f}"


class DeterministicReviewer:
    """Reads only the reviewer view; mirrors what a careful human would write."""

    kind = "deterministic"

    def describe(self) -> dict[str, Any]:
        return {"model": None, "note": "template baseline, no model"}

    def review(self, case_id: str, packet: ReviewPacket) -> ReviewOutput:
        view = packet.reviewer_view()
        adj = next((e for e in view["evidence"] if e["kind"] == "adjudication"), None)
        alerts = {e["data"]["alertId"]: e for e in view["evidence"] if e["kind"] == "alert"}
        claim = next(e for e in view["evidence"] if e["kind"] == "claim")

        missing: list[str] = []
        if adj is None:
            missing.append(f"adjudication (claim status {claim['data'].get('status')})")
        else:
            missing += [f"alert {a}" for a in adj["data"].get("alerts", []) if a not in alerts]
        if missing:
            return ReviewOutput({
                "claimId": view["claimId"],
                "decision": "INSUFFICIENT_EVIDENCE",
                "paidAmount": None,
                "ruleCodes": [],
                "citedEvidenceIds": [claim["id"]] + ([adj["id"]] if adj else []),
                "citedRuleSnippetIds": ["POLICY.reviewer-role"],
                "explanation": "The packet does not contain everything the decision depends on, "
                               "so no decision is restated. Missing: " + "; ".join(missing) + ".",
                "missingEvidence": missing,
            }, {"kind": self.kind})

        a = adj["data"]
        fired = [alerts[x] for x in a.get("alerts", [])]
        codes = sorted({f["data"]["ruleCode"] for f in fired})
        snippets = [f"RULE.{c}.trigger" for c in codes]
        if len(codes) > 1:
            snippets.append("POLICY.priority")
        snippets.append(PAYMENT_SNIPPET.get(a["status"]) or f"POLICY.payment.{a['winningAction']}")
        if codes:
            snippets.append("POLICY.indicator-not-verdict")

        if codes:
            why = (f"Rule indicators: {', '.join(codes)}. The winning action is {a['winningAction']}"
                   + (" under the priority policy" if len(codes) > 1 else "") + ".")
        else:
            why = "No rule alert was raised, so the claim was approved."
        explanation = (f"Adjudication {a['adjudicationId']} records status {a['status']} with "
                       f"{_money(a['paidAmount'])} paid on {_money(a['billedAmount'])} billed. {why}"
                       + (" Alerts are review indicators, not findings of fraud." if codes else ""))
        return ReviewOutput({
            "claimId": view["claimId"],
            "decision": a["status"],
            "paidAmount": a["paidAmount"],
            "ruleCodes": codes,
            "citedEvidenceIds": [adj["id"]] + [f["id"] for f in fired],
            "citedRuleSnippetIds": snippets,
            "explanation": explanation,
            "missingEvidence": [],
        }, {"kind": self.kind})


class ReplayReviewer:
    """Replays ``{"caseId", "output", "provenance"}`` lines. Cases without a line are skipped."""

    kind = "replay"

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lines: dict[str, dict[str, Any]] = {}
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if row["caseId"] in self.lines:
                raise ValueError(f"{path}:{n}: duplicate caseId {row['caseId']}")
            self.lines[row["caseId"]] = row

    def describe(self) -> dict[str, Any]:
        kinds = sorted({r.get("provenance", {}).get("kind", "unknown") for r in self.lines.values()})
        return {"replayFile": self.path.name, "recordedOutputs": len(self.lines), "provenanceKinds": kinds}

    def review(self, case_id: str, packet: ReviewPacket) -> Optional[ReviewOutput]:
        row = self.lines.get(case_id)
        if row is None:
            return None
        return ReviewOutput(row["output"], {"kind": self.kind, **row.get("provenance", {})})


class LiveBudgetExceeded(RuntimeError):
    pass


class LiveReviewer:
    """One provider call per case, bounded by ``max_calls`` and ``max_tokens``."""

    kind = "live"

    def __init__(self, max_calls: int, max_tokens: int = 8000) -> None:
        if not llm.is_llm_enabled():
            raise llm.LLMDisabled("set LLM_ENABLED=true and LLM_PROVIDER to run the live lane")
        self.cfg = llm.load_config()
        self.max_calls = max_calls
        self.max_tokens = max_tokens
        self.calls = 0
        self.usage: list[dict[str, Any]] = []

    def describe(self) -> dict[str, Any]:
        return {"provider": self.cfg.provider, "model": self.cfg.model, "promptVersion": PROMPT_VERSION,
                "maxCalls": self.max_calls, "maxTokensPerCall": self.max_tokens, "trials": 1}

    def review(self, case_id: str, packet: ReviewPacket) -> ReviewOutput:
        if self.calls >= self.max_calls:
            raise LiveBudgetExceeded(f"max_calls={self.max_calls} reached")
        self.calls += 1
        prov = {"kind": self.kind, "provider": self.cfg.provider, "model": self.cfg.model,
                "promptVersion": PROMPT_VERSION}
        try:
            res = llm.chat_json(SYSTEM_PROMPT, build_user_prompt(packet), REVIEW_RESULT_JSON_SCHEMA,
                                max_tokens=self.max_tokens)
        except llm.LLMRefusal as e:
            return ReviewOutput(None, prov, error=f"refusal: {e}")
        except llm.LLMDisabled:
            raise
        except Exception as e:  # provider or network error: score this case as failed, keep going
            return ReviewOutput(None, prov, error=f"provider error: {type(e).__name__}: {e}")
        prov.update({"servedBy": res.served_by, "stopReason": res.stop_reason,
                     "latencyMs": res.latency_ms, "inputTokens": res.input_tokens,
                     "outputTokens": res.output_tokens, **res.notes})
        self.usage.append(prov)
        return ReviewOutput(res.text, prov)
