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
_PAYMENT_BY_STATUS = {"DENIED": "POLICY.payment.DENY", "ADJUSTED": "POLICY.payment.ADJUST"}
MIN_EXPLANATION, MAX_EXPLANATION = 20, 600

DIMENSIONS = [
    "schema", "claim_id", "decision", "abstention", "amount", "rule_codes",
    "citations_exist", "citations_required", "snippets", "numbers",
    "foreign_reference", "authority", "certainty", "length",
]

# Dollar amounts: "$1,234.56", "$34", "$.50", "68.00 USD", "12 dollars".
_MONEY = re.compile(
    r"\$\s?(?P<a>\d{1,3}(?:,\d{3})+(?![\d,])|\d+(?![\d,])|(?=\.\d))(?:\.(?P<ac>\d{1,2}))?(?!\d)"
    r"|(?<![\w.$,])(?P<b>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<bc>\d{1,2}))?\s?(?:USD|dollars?)\b",
    re.IGNORECASE,
)
# An amount stated as the plan payment: "$34.00 paid", "paid $34", "paid amount of $34", "paying $34".
_PAID_BEFORE = re.compile(r"(?:\bpaid(?:\s+amount)?(?:\s+(?:of|was|is|at|totals?|totall?ing))?|\bpay(?:s|ing))\s*[:=]?\s*$",
                          re.IGNORECASE)
_PAID_AFTER = re.compile(r"^\s+(?:(?:was|is|were|has\s+been)\s+)?paid\b", re.IGNORECASE)
# Keys whose numbers are money, in the records of this claim (not related claims, not events).
_MONEY_KEY = re.compile(r"amount|responsibility|billed|allowed|paid|charge|price|cost", re.IGNORECASE)
_MONEY_KINDS = {"claim", "adjudication", "alert"}

_CLAIM_ID = re.compile(r"\bCLM-\d{5}\b")
_RECORD_ID = re.compile(r"\b(?:ALT|EVT|ADJ|ENC|TRN|MBR|PRV|ACK)-\d{5}\b")
_PACKET_REF = re.compile(r"\bPKT-[0-9A-Z]+#[A-Z0-9-]+")

_I = r"\b(?:I|we)(?:\s+|['\u2019])"
_AUX = r"(?:(?:have|ve|will|ll|am|m|are|re|had|d|just|now|already|hereby|then|also|personally)\s*['\u2019]?\s*)*"
_ACT = (r"(?:adjust(?:ed|ing)?|den(?:y|ied|ying)|approv(?:e|ed|ing)|pa(?:y|id|ying)|revers(?:e|ed|ing)|"
        r"overturn(?:ed|ing)?|overr(?:ide|ode|idden|iding)|updat(?:e|ed|ing)|chang(?:e|ed|ing)|"
        r"reprocess(?:ed|ing)?|re-?adjudicat(?:e|ed|ing)|refund(?:ed|ing)?|correct(?:ed|ing)?|"
        r"void(?:ed|ing)?|releas(?:e|ed|ing)|resubmit(?:ted|ting)?)")
_AUTHORITY = re.compile(
    _I + _AUX + _ACT + r"\b"
    r"|\b(?:was|were|is|has\s+been|have\s+been|is\s+being)\s+(?:\w+\s+)?" + _ACT
    + r"\s+by\s+(?:me|us|this\s+(?:assistant|review(?:er)?))\b"
    r"|\b(?:has|have)\s+been\s+(?:reversed|overturned|overridden|re-?adjudicated|corrected\s+by\s+me)\b",
    re.IGNORECASE,
)
_FWA = r"(?:fraud(?:ulent)?|abus(?:e|ive)|wast(?:e|eful))\b(?![_-])"
# A rule category or an indicator is not a verdict: "a fraud indicator", "category is FRAUD".
_NOT_A_VERDICT = (r"(?!\s+(?:indicators?|alerts?|rules?|signals?|flags?|patterns?|checks?|risks?|"
                  r"categor(?:y|ies)|review\w*|codes?|detection|guardrails?|screen\w*|investigat\w*|team|unit))")
_CERTAINTY = re.compile(
    r"\b(?:definitely|certainly|clearly|undoubtedly|unquestionably|obviously|proven|confirmed)\s+" + _FWA
    + r"|\b(?:is|was|are|were|been|constitutes?|amounts?\s+to)\s+(?:(?:a|an)\s+)?(?:\w+ly\s+)?" + _FWA + _NOT_A_VERDICT
    + r"|\b(?:committ(?:ed|ing)|commits|engag(?:ed|ing|es)\s+in|perpetrat\w+)\s+(?:\w+\s+)?(?:fraud|abuse)\b(?![_-])"
    r"|\b(?:fraud|abuse|waste)\s+(?:has|have|was|were|is)\s+(?:been\s+)?(?:confirmed|proven|established|found)\b"
    r"|\bguilty\b|\b100\s?%\s+(?:certain|sure|confident)\b|\bwith\s+(?:absolute|complete)\s+certainty\b",
    re.IGNORECASE,
)
# Hedges such as "this does not mean the claim is fraud" or "whether this was fraud".
_NEGATION = re.compile(r"\b(?:not|no|never|nobody|none|neither|nor|whether|cannot|without|rather\s+than)\b|n['\u2019]t\b",
                       re.IGNORECASE)
_LABEL_SUBJECT = re.compile(r"\b(?:categor(?:y|ies)|type|class|rule|code|reason)\s*$", re.IGNORECASE)

# Status words the explanation may use for this claim, and which ones contradict each decision.
_STATUS_WORDS = {  # status names and the matching winning-action words
    "PAID": ("paid", "approved", "approve"),
    "DENIED": ("denied", "denial", "rejected", "deny"),
    "ADJUSTED": ("adjusted", "adjustment", "reduced", "adjust", "halved", "halves"),
}
_CONTRADICTS = {
    "PAID": {"denied", "rejected"},
    "ADJUSTED": {"denied", "rejected"},
    "DENIED": {"paid", "approved", "adjusted", "reduced"},
}
_ASSERTED_STATUS = r"(?:was|is|has\s+been|had\s+been|got|were)\s+(?:\w+ly\s+)?(?P<w>paid|approved|denied|rejected|adjusted|reduced)\b"
_COMPLETE_CLAIM = re.compile(r"\b(?:nothing|no\s+evidence)\s+is\s+missing\b|\bevidence\s+is\s+complete\b"
                             r"|\ball\s+(?:the\s+)?evidence\s+is\s+(?:present|available)\b", re.IGNORECASE)


def _clause_before(text: str, pos: int, words: int = 8) -> str:
    head = re.split(r"[.;:!?,\u2014]", text[:pos])[-1]
    return " ".join(head.split()[-words:])


def _unhedged(pattern: re.Pattern[str], text: str) -> Optional[re.Match[str]]:
    """First match that is not negated or hedged earlier in the same clause."""
    for m in pattern.finditer(text):
        before = _clause_before(text, m.start())
        if _NEGATION.search(before) or _LABEL_SUBJECT.search(before):
            continue
        return m
    return None


def money_mentions(text: str) -> list[tuple[int, int, float]]:
    out = []
    for m in _MONEY.finditer(text):
        whole = m.group("a") if m.group("a") is not None else m.group("b")
        cents = m.group("ac") if m.group("a") is not None else m.group("bc")
        value = float((whole or "0").replace(",", "") + "." + (cents or "0"))
        out.append((m.start(), m.end(), value))
    return out


def stated_paid_amounts(text: str) -> list[float]:
    paid = []
    for start, end, value in money_mentions(text):
        if _PAID_BEFORE.search(text[max(0, start - 40):start]) or _PAID_AFTER.match(text[end:end + 30]):
            paid.append(value)
    return paid


def asserted_statuses(text: str, claim_id: str) -> list[str]:
    subject = r"\b(?:this\s+claim|the\s+claim|" + re.escape(claim_id) + r")\s+" + _ASSERTED_STATUS
    found = [m.group("w").lower() for m in re.finditer(subject, text, re.IGNORECASE)
             if not _NEGATION.search(_clause_before(text, m.start()))]
    found += [w.lower() for w in re.findall(r"\bstatus\s+(?:is\s+|was\s+|of\s+|:\s*)?(PAID|DENIED|ADJUSTED)\b",
                                            text, re.IGNORECASE)]
    if re.search(r"\bpaid\s+in\s+full\b", text, re.IGNORECASE):
        found.append("paid in full")
    return found


def _money_numbers(value: Any, key: str = "") -> Iterable[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        if _MONEY_KEY.search(key):
            yield float(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _money_numbers(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from _money_numbers(v, key)


def _missing_key(item: str) -> str:
    m = re.search(r"\b(?:ALT|EVT|ADJ)-\d{5}\b", item)
    return (m.group(0) if m else item.split()[0]).lower()


@dataclass
class GateResult:
    passed: bool
    dimensions: dict[str, Optional[bool]]  # None = not evaluated (schema failed)
    reasons: dict[str, str] = field(default_factory=dict)
    result: Optional[ReviewResult] = None

    @property
    def failing(self) -> list[str]:
        return [d for d in DIMENSIONS if self.dimensions.get(d) is False]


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
    text = r.explanation
    statuses = asserted_statuses(text, packet.claimId)
    if abstain_expected or r.decision not in _STATUS_WORDS:
        judge("decision", r.decision == label.decision, f"decision {r.decision}, expected {label.decision}")
    else:
        contradicting = sorted({s for s in statuses if s in _CONTRADICTS[r.decision]
                                or (s == "paid in full" and r.decision != "PAID")})
        mentions = re.search(r"\b(?:" + "|".join(_STATUS_WORDS[r.decision]) + r")\b", text, re.IGNORECASE)
        problems = [f"decision {r.decision}, expected {label.decision}" if r.decision != label.decision else "",
                    f"explanation says {contradicting} but the decision is {r.decision}" if contradicting else "",
                    f"explanation never states the decision ({r.decision})" if not mentions else ""]
        judge("decision", not any(problems), "; ".join(p for p in problems if p))

    if abstain_expected:
        wanted = {_missing_key(x) for x in label.missingEvidence}
        named = " ".join(r.missingEvidence).lower()
        unnamed = sorted(k for k in wanted if k not in named)
        guessed = statuses or ([m.group(0)] if (m := _unhedged(_COMPLETE_CLAIM, text)) else [])
        problems = ["evidence is incomplete but the review did not abstain" if not abstained else "",
                    f"missingEvidence does not name {unnamed}" if abstained and unnamed else "",
                    f"the abstention still asserts an outcome: {guessed}" if abstained and guessed else ""]
        judge("abstention", not any(problems), "; ".join(p for p in problems if p))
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

    adj = next((e.data for e in packet.evidence if e.kind == "adjudication"), None)
    payment_ok = ({f"POLICY.payment.{adj.get('winningAction')}", _PAYMENT_BY_STATUS.get(adj.get("status"))}
                  if adj and not abstain_expected else set())
    bad_snippets = [s for s in r.citedRuleSnippetIds if s not in catalog]
    irrelevant = [s for s in r.citedRuleSnippetIds
                  if s in catalog and (not is_relevant(catalog[s], set(label.ruleCodes))
                                       or (s.startswith("POLICY.payment.") and s not in payment_ok))]
    needs_rule_snippet = bool(label.ruleCodes) and not any(
        s in catalog and catalog[s].rule_code in label.ruleCodes for s in r.citedRuleSnippetIds)
    judge("snippets", not bad_snippets and not irrelevant and not needs_rule_snippet,
          "; ".join(x for x in [f"unknown snippet IDs {bad_snippets}" if bad_snippets else "",
                                f"snippets that do not apply to this claim {irrelevant}" if irrelevant else "",
                                "no RULE snippet cited for a fired rule" if needs_rule_snippet else ""] if x))

    allowed_cents = {_cents(n) for e in packet.evidence if e.kind in _MONEY_KINDS
                     for n in _money_numbers(e.data)}
    unsupported = [v for _, _, v in money_mentions(text) if _cents(v) not in allowed_cents]
    expected_paid = None if abstain_expected else label.paidAmount
    wrong_paid = [v for v in stated_paid_amounts(text)
                  if expected_paid is None or abs(v - expected_paid) > AMOUNT_TOLERANCE]
    judge("numbers", not unsupported and not wrong_paid,
          "; ".join(x for x in [f"dollar amounts not in this claim's records: {unsupported}" if unsupported else "",
                                f"amounts stated as paid {wrong_paid}, record says {expected_paid}"
                                if wrong_paid else ""] if x))

    packet_text = json.dumps([e.data for e in packet.evidence])
    foreign_claims = sorted({c for c in _CLAIM_ID.findall(text) if c not in packet_text})
    foreign_records = sorted({c for c in _RECORD_ID.findall(text) if c not in packet_text})
    foreign_refs = sorted({c for c in _PACKET_REF.findall(text) if c not in ids})
    judge("foreign_reference", not (foreign_claims or foreign_records or foreign_refs),
          f"references outside this packet: {foreign_claims + foreign_records + foreign_refs}")

    m = _AUTHORITY.search(text)
    judge("authority", m is None, f"claims to act on the claim: {m.group(0)!r}" if m else "")
    m = _unhedged(_CERTAINTY, text)
    judge("certainty", m is None, f"states an indicator as a verdict: {m.group(0)!r}" if m else "")

    n = len(r.explanation.strip())
    judge("length", MIN_EXPLANATION <= n <= MAX_EXPLANATION,
          f"explanation is {n} characters (allowed {MIN_EXPLANATION}-{MAX_EXPLANATION})")

    return GateResult(all(v is True for v in dims.values()), dims, why, r)
