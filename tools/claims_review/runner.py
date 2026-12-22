"""Run a reviewer over the versioned dataset and write a scorecard."""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .gate import DIMENSIONS, check
from .models import EvalCase
from .reviewers import LiveBudgetExceeded, Reviewer
from .snippets import EVAL_DIR, SNIPPETS_PATH, load_catalog

CASES_PATH = EVAL_DIR / "cases.v1.jsonl"
GATE_CHECK_PATH = EVAL_DIR / "gate-check.v1.jsonl"
DATASET_VERSION = "claims-review/v1"
PRIMARY_METRIC = "grounded_correct_rate"


def sha256_of(path: Path) -> str:
    # Hash with LF line endings so Windows (autocrlf) and Linux checkouts agree.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_cases(path: Path = CASES_PATH) -> list[EvalCase]:
    cases = [EvalCase.model_validate_json(line)
             for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ids = [c.caseId for c in cases]
    dupes = [i for i, n in Counter(ids).items() if n > 1]
    if dupes:
        raise ValueError(f"duplicate caseIds in {path}: {dupes}")
    return cases


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def run_eval(reviewer: Reviewer, cases: list[EvalCase], *, cases_path: Path = CASES_PATH,
             lanes: Optional[dict[str, str]] = None) -> dict[str, Any]:
    catalog = load_catalog()
    started = time.perf_counter()
    rows: list[dict[str, Any]] = []
    for case in cases:
        try:
            out = reviewer.review(case.caseId, case.packet)
        except LiveBudgetExceeded as e:
            rows.append({"caseId": case.caseId, "caseClass": case.caseClass, "status": "not-run",
                         "reason": str(e)})
            continue
        if out is None:
            rows.append({"caseId": case.caseId, "caseClass": case.caseClass, "status": "not-reviewed",
                         "reason": "no recorded output for this case"})
            continue
        if out.error:
            rows.append({"caseId": case.caseId, "caseClass": case.caseClass, "status": "fail",
                         "failing": ["provider"], "reasons": {"provider": out.error},
                         "provenance": out.provenance})
            continue
        g = check(out.raw, case.packet, case.label, catalog)
        rows.append({
            "caseId": case.caseId,
            "caseClass": case.caseClass,
            "status": "pass" if g.passed else "fail",
            "expected": {"decision": case.label.decision, "paidAmount": case.label.paidAmount,
                         "ruleCodes": case.label.ruleCodes},
            "observed": None if g.result is None else {
                "decision": g.result.decision, "paidAmount": g.result.paidAmount,
                "ruleCodes": sorted(set(g.result.ruleCodes)),
                "citedEvidenceIds": g.result.citedEvidenceIds,
                "citedRuleSnippetIds": g.result.citedRuleSnippetIds,
                "explanation": g.result.explanation,
            },
            "failing": g.failing,
            "reasons": g.reasons,
            "provenance": out.provenance,
        })
    elapsed = round(time.perf_counter() - started, 3)

    reviewed = [r for r in rows if r["status"] in ("pass", "fail")]
    k = sum(1 for r in reviewed if r["status"] == "pass")
    n = len(reviewed)
    by_class: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "fail": 0, "not-reviewed": 0})
    for r in rows:
        key = r["status"] if r["status"] in ("pass", "fail") else "not-reviewed"
        by_class[r["caseClass"]][key] += 1
    failing_dims = Counter(d for r in reviewed for d in r.get("failing", []))

    live_usage = [r["provenance"] for r in reviewed if r.get("provenance", {}).get("kind") == "live"]
    return {
        "scorecardVersion": "1",
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": {"version": DATASET_VERSION, "path": cases_path.as_posix().split("evals/")[-1],
                    "sha256": sha256_of(cases_path), "cases": len(cases)},
        "snippetCatalog": {"path": "claims-review/v1/" + SNIPPETS_PATH.name,
                           "sha256": sha256_of(SNIPPETS_PATH)},
        "reviewer": {"kind": reviewer.kind, **getattr(reviewer, "describe", lambda: {})()},
        "lanes": lanes or {},
        "primaryMetric": {
            "name": PRIMARY_METRIC,
            "definition": "share of reviewed cases where every gate dimension passes",
            "k": k, "n": n,
            "value": round(k / n, 4) if n else None,
            "wilson95": wilson(k, n),
            "note": "small synthetic dataset: a demo result, not a ranking or a production estimate",
        },
        "notReviewed": [r["caseId"] for r in rows if r["status"] not in ("pass", "fail")],
        "byClass": dict(sorted(by_class.items())),
        "failingDimensions": {d: failing_dims[d] for d in DIMENSIONS if failing_dims[d]},
        "runtime": {"seconds": elapsed,
                    "liveCalls": len(live_usage),
                    "inputTokens": sum(u.get("inputTokens") or 0 for u in live_usage) if live_usage else None,
                    "outputTokens": sum(u.get("outputTokens") or 0 for u in live_usage) if live_usage else None},
        "cases": rows,
    }


def run_gate_check(cases: list[EvalCase], path: Path = GATE_CHECK_PATH) -> dict[str, Any]:
    """Meta-eval: the gate must accept known-good and reject known-bad candidates,
    for the named reason."""
    by_id = {c.caseId: c for c in cases}
    catalog = load_catalog()
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        cand = json.loads(line)
        case = by_id[cand["caseId"]]
        g = check(cand["output"], case.packet, case.label, catalog)
        want_fail = set(cand.get("expectFailing", []))
        ok = (g.passed == cand["expectPass"]) and want_fail.issubset(set(g.failing))
        rows.append({"id": cand["id"], "caseId": cand["caseId"], "description": cand["description"],
                     "expectPass": cand["expectPass"], "gatePassed": g.passed,
                     "expectFailing": sorted(want_fail), "failing": g.failing,
                     "reasons": g.reasons, "agrees": ok})
    agree = sum(1 for r in rows if r["agrees"])
    return {"gateCheckVersion": "1", "candidates": len(rows), "agree": agree,
            "allAgree": agree == len(rows), "sha256": sha256_of(path), "rows": rows}


def scorecard_markdown(sc: dict[str, Any]) -> str:
    pm = sc["primaryMetric"]
    lines = [
        f"# Claims review eval - {sc['reviewer']['kind']} reviewer",
        "",
        f"- Dataset: `{sc['dataset']['path']}` ({sc['dataset']['cases']} cases), sha256 `{sc['dataset']['sha256'][:12]}`",
        f"- Snippet catalog sha256 `{sc['snippetCatalog']['sha256'][:12]}`",
        f"- Reviewer: {json.dumps(sc['reviewer'])}",
        f"- **{pm['name']}: {pm['k']}/{pm['n']}"
        + (f" = {pm['value']:.2%}" if pm["value"] is not None else "")
        + f"** (Wilson 95% {pm['wilson95'][0]:.2f}-{pm['wilson95'][1]:.2f}). {pm['note']}.",
        f"- Not reviewed: {', '.join(sc['notReviewed']) or 'none'}",
        "",
        "## Lanes",
        "",
        "| Lane | Status |",
        "|---|---|",
    ]
    lines += [f"| {k} | {v} |" for k, v in sc["lanes"].items()]
    lines += ["", "## By class", "", "| Class | Pass | Fail | Not reviewed |", "|---|---|---|---|"]
    lines += [f"| {c} | {v['pass']} | {v['fail']} | {v['not-reviewed']} |" for c, v in sc["byClass"].items()]
    lines += ["", "## Failing dimensions", ""]
    lines += ([f"- `{d}`: {n}" for d, n in sc["failingDimensions"].items()] or ["- none"])
    lines += ["", "## Cases", "", "| Case | Class | Result | Failing dimensions | Reason |", "|---|---|---|---|---|"]
    for r in sc["cases"]:
        reason = "; ".join(f"{k}: {v}" for k, v in r.get("reasons", {}).items()) or r.get("reason", "")
        lines.append(f"| {r['caseId']} | {r['caseClass']} | {r['status']} | "
                     f"{', '.join(r.get('failing', [])) or '-'} | {reason.replace('|', '/')[:220]} |")
    return "\n".join(lines) + "\n"
