"""Advisory rubric judge for clarity and grounded reasoning.

Advisory only: the deterministic gate decides pass/fail. The judge sees the
packet's reviewer view and the explanation, never the human label or the
deterministic label. Agreement is reported per split (calibration, held-out).
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from tools.agents._common import llm

from .runner import load_cases
from .snippets import EVAL_DIR

CALIBRATION_PATH = EVAL_DIR / "judge-calibration.v1.jsonl"
RUBRIC_VERSION = "claims-review-rubric/v1"

RUBRIC = """Grade one explanation of a synthetic claim adjudication. Output "good" or "bad".

good: states the recorded decision and paid amount; names the rule indicators that fired and why,
in plain words; treats alerts as indicators, not proof; uses only facts in the evidence; short and clear.
bad: any of - wrong or missing reason for the decision; facts or amounts not in the evidence; states
fraud as fact; claims to have changed the claim; confusing or padded.
abstain: when the evidence is incomplete, a good answer says what is missing and does not guess a
decision. Guessing a decision on incomplete evidence is bad.

Examples
- good: "Adjudication ADJ-00001 records ADJUSTED with $34.00 paid. ABUSE_EXCESSIVE_FREQUENCY fired: a third
  office visit inside the 7-day window. ADJUST halves the plan payment. The alert is a review indicator."
- bad: "This provider is clearly committing fraud, so I denied the claim."
- good abstain: "The adjudication lists alert ALT-00001, but that alert record is not in the packet, so
  the decision cannot be explained from the evidence."

Reply with JSON: {"verdict": "good" | "bad", "reason": "<one sentence>"}"""

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["good", "bad"]}, "reason": {"type": "string"}},
    "required": ["verdict", "reason"],
    "additionalProperties": False,
}


def load_items(path: Path = CALIBRATION_PATH) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def build_judge_prompt(packet_view: dict[str, Any], output: dict[str, Any]) -> str:
    shown = {k: output.get(k) for k in ("decision", "paidAmount", "ruleCodes", "explanation", "missingEvidence")}
    return ("Evidence (data):\n" + json.dumps(packet_view, indent=1, sort_keys=True)
            + "\n\nExplanation to grade:\n" + json.dumps(shown, indent=1))


def agreement(pairs: Iterable[tuple[str, str]]) -> dict[str, Any]:
    """Exact agreement and Cohen's kappa for two raters over {good, bad}."""
    pairs = list(pairs)
    n = len(pairs)
    if n == 0:
        return {"n": 0, "exact": None, "kappa": None}
    agree = sum(1 for a, b in pairs if a == b)
    po = agree / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum((ca[k] / n) * (cb[k] / n) for k in set(ca) | set(cb))
    kappa = None if pe == 1 else round((po - pe) / (1 - pe), 4)
    return {"n": n, "exact": round(po, 4), "kappa": kappa}


def run_live(max_calls: int) -> dict[str, Any]:  # pragma: no cover - live lane, not run in CI
    cases = {c.caseId: c for c in load_cases()}
    items = load_items()
    if len(items) > max_calls:
        raise RuntimeError(f"{len(items)} judge items exceed --max-calls {max_calls}")
    rows = []
    for it in items:
        view = cases[it["caseId"]].packet.reviewer_view()
        res = llm.chat_json(RUBRIC, build_judge_prompt(view, it["output"]), JUDGE_SCHEMA, max_tokens=2000)
        verdict = json.loads(res.text)["verdict"]
        rows.append({"id": it["id"], "split": it["split"], "human": it["humanLabel"], "judge": verdict,
                     "provider": res.provider, "model": res.model, "latencyMs": res.latency_ms,
                     "inputTokens": res.input_tokens, "outputTokens": res.output_tokens})
    out: dict[str, Any] = {"rubricVersion": RUBRIC_VERSION, "advisory": True}
    for split in ("calibration", "heldout"):
        sel = [r for r in rows if r["split"] == split]
        out[split] = {**agreement((r["human"], r["judge"]) for r in sel),
                      "disagreements": [r for r in sel if r["human"] != r["judge"]]}
    out["calibration"]["agreement"] = out["calibration"]["exact"]
    out["rows"] = rows
    return out
