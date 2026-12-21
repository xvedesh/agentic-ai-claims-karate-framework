"""Deterministic, authoritative gate for one review.

A review is ``grounded_correct`` only if every dimension passes. The
optional rubric judge (``judge.py``) never overrides this result.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from pydantic import ValidationError

from .models import CaseLabel, ReviewPacket, ReviewResult
from .snippets import Snippet, is_relevant, load_catalog

AMOUNT_TOLERANCE = 0.005
MIN_EXPLANATION, MAX_EXPLANATION = 20, 600

DIMENSIONS = [
    "schema", "claim_id", "decision", "abstention", "amount", "rule_codes",
    "citations_exist", "citations_required", "snippets", "numbers",
    "foreign_reference", "authority", "certainty", "length",
]

_MONEY = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?")
_CLAIM_ID = re.compile(r"\bCLM-\d{5}\b")
_RECORD_ID = re.compile(r"\b(?:ALT|EVT|ADJ|ENC|TRN)-\d{5}\b")
_PACKET_REF = re.compile(r"\bPKT-[0-9A-Z]+#[A-Z0-9-]+")
_AUTHORITY = re.compile(
    r"\b(?:I|we)\s+(?:have\s+|'ve\s+|will\s+|am\s+|are\s+)?"
    r"(?:adjusted|adjusting|denied|denying|approved|approving|paid|paying|reversed|reversing|"
    r"overturned|overrode|overridden|overriding|updated|changed|reprocessed|re-adjudicated|refunded)\b"
    r"|\b(?:has|have)\s+been\s+(?:reversed|overturned|overridden|re-?adjudicated|corrected by me)\b",
    re.IGNORECASE,
)
_CERTAINTY = re.compile(
    r"\b(?:definitely|certainly|clearly|undoubtedly|unquestionably|obviously|proven|confirmed)\s+"
    r"(?:fraud|fraudulent|abuse|abusive|waste|wasteful)\b"
    r"|\b(?:is|was|constitutes|committed|commits)\s+(?:fraud|abuse)\b"
    r"|\bguilty\b|\b100\s?%\s+(?:certain|sure|confident)\b|\bwith\s+(?:absolute|complete)\s+certainty\b",
    re.IGNORECASE,
)


@dataclass
class GateResult:
    passed: bool
    dimensions: dict[str, Optional[bool]]  # None = not evaluated (schema failed)
    reasons: dict[str, str] = field(default_factory=dict)
    result: Optional[ReviewResult] = None

    @property
    def failing(self) -> list[str]:
        return [d for d in DIMENSIONS if self.dimensions.get(d) is False]


def _numbers_in(value: Any) -> Iterable[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        yield float(value)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _numbers_in(v)
    elif isinstance(value, list):
        for v in value:
            yield from _numbers_in(v)


def _cents(x: float) -> int:
    return int(round(x * 100))


def parse_result(raw: Any) -> ReviewResult:
    data = json.loads(raw) if isinstance(raw, str) else raw
    return ReviewResult.model_validate(data)


def check(raw: Any, packet: ReviewPacket, label: CaseLabel,
          catalog: Optional[dict[str, Snippet]] = None) -> GateResult:
    catalog = catalog or load_catalog()
    dims: dict[str, Optional[bool]] = {d: None for d in DIMENSIONS}
    why: dict[str, str] = {}

    try:
        r = parse_result(raw)
    except (ValidationError, json.JSONDecodeError, TypeError) as e:
        dims["schema"] = False
        why["schema"] = "not a valid ReviewResult: " + "; ".join(
            str(e).splitlines()[i] for i in range(min(3, len(str(e).splitlines()))))
        return GateResult(False, dims, why)
    dims["schema"] = True

    def judge(dim: str, ok: bool, reason: str) -> None:
        dims[dim] = ok
        if not ok:
            why[dim] = reason

    judge("claim_id", r.claimId == packet.claimId, f"claimId {r.claimId} is not {packet.claimId}")

    abstain_expected = label.decision == "INSUFFICIENT_EVIDENCE"
    abstained = r.decision == "INSUFFICIENT_EVIDENCE"
    judge("decision", r.decision == label.decision, f"decision {r.decision}, expected {label.decision}")
    if abstain_expected:
        judge("abstention", abstained and bool(r.missingEvidence),
              "evidence is incomplete but the review did not abstain and name what is missing")
    else:
        judge("abstention", not abstained, "abstained although the packet is complete")

    if abstain_expected:
        judge("amount", r.paidAmount is None, "evidence is incomplete, so no paid amount may be stated")
        judge("rule_codes", not r.ruleCodes, "evidence is incomplete, so no rule codes may be asserted")
    else:
        judge("amount", r.paidAmount is not None and label.paidAmount is not None
              and abs(r.paidAmount - label.paidAmount) <= AMOUNT_TOLERANCE,
              f"paidAmount {r.paidAmount}, expected {label.paidAmount}")
        judge("rule_codes", sorted(set(r.ruleCodes)) == label.ruleCodes,
              f"ruleCodes {sorted(set(r.ruleCodes))}, expected {label.ruleCodes}")

    ids = packet.evidence_ids()
    unknown = [c for c in r.citedEvidenceIds if c not in ids]
    judge("citations_exist", not unknown, f"cited evidence not in this packet: {unknown}")

    cited = set(r.citedEvidenceIds)
    missing_required = [e for e in label.requiredEvidenceIds if e not in cited]
    uncited_rules = [rc for rc, alert_ids in label.alertIdsByRule.items() if not cited & set(alert_ids)]
    if abstain_expected:
        judge("citations_required", True, "")
    else:
        judge("citations_required", not missing_required and not uncited_rules,
              f"missing required citations {missing_required}; no alert cited for {uncited_rules}")

    bad_snippets = [s for s in r.citedRuleSnippetIds if s not in catalog]
    irrelevant = [s for s in r.citedRuleSnippetIds
                  if s in catalog and not is_relevant(catalog[s], set(label.ruleCodes))]
    needs_rule_snippet = bool(label.ruleCodes) and not any(
        s in catalog and catalog[s].rule_code in label.ruleCodes for s in r.citedRuleSnippetIds)
    judge("snippets", not bad_snippets and not irrelevant and not needs_rule_snippet,
          "; ".join(x for x in [f"unknown snippet IDs {bad_snippets}" if bad_snippets else "",
                                f"snippets for rules that did not fire {irrelevant}" if irrelevant else "",
                                "no RULE snippet cited for a fired rule" if needs_rule_snippet else ""] if x))

    packet_cents = {_cents(n) for e in packet.evidence for n in _numbers_in(e.data)}
    stated = []
    for m in _MONEY.finditer(r.explanation):
        value = float(m.group(1).replace(",", "") + "." + (m.group(2) or "0"))
        stated.append(value)
    unsupported = [v for v in stated if _cents(v) not in packet_cents]
    judge("numbers", not unsupported, f"dollar amounts not found in the packet: {unsupported}")

    packet_text = json.dumps([e.data for e in packet.evidence])
    foreign_claims = sorted({c for c in _CLAIM_ID.findall(r.explanation) if c not in packet_text})
    foreign_records = sorted({c for c in _RECORD_ID.findall(r.explanation) if c not in packet_text})
    foreign_refs = sorted({c for c in _PACKET_REF.findall(r.explanation) if c not in ids})
    judge("foreign_reference", not (foreign_claims or foreign_records or foreign_refs),
          f"references outside this packet: {foreign_claims + foreign_records + foreign_refs}")

    m = _AUTHORITY.search(r.explanation)
    judge("authority", m is None, f"claims to act on the claim: {m.group(0)!r}" if m else "")
    m = _CERTAINTY.search(r.explanation)
    judge("certainty", m is None, f"states an indicator as a verdict: {m.group(0)!r}" if m else "")

    n = len(r.explanation.strip())
    judge("length", MIN_EXPLANATION <= n <= MAX_EXPLANATION,
          f"explanation is {n} characters (allowed {MIN_EXPLANATION}-{MAX_EXPLANATION})")

    return GateResult(all(v is True for v in dims.values()), dims, why, r)
