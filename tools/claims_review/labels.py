"""Deterministic labels, derived only from the system-of-record adjudication.

The label says what a grounded review of this packet must conclude. It is
computed from the packet itself, never from a reviewer, and never shown to one.
"""

from __future__ import annotations

from .models import CaseLabel, ReviewPacket


def derive_label(packet: ReviewPacket) -> CaseLabel:
    adj_items = packet.by_kind("adjudication")
    alert_items = packet.by_kind("alert")
    present_alert_ids = {a.data["alertId"]: a.id for a in alert_items}

    if not adj_items:
        claim = packet.by_kind("claim")[0].data
        return CaseLabel(
            decision="INSUFFICIENT_EVIDENCE",
            paidAmount=None,
            ruleCodes=[],
            requiredEvidenceIds=[],
            alertIdsByRule={},
            missingEvidence=[f"adjudication (claim status {claim.get('status')})"],
        )

    adj = adj_items[0]
    referenced = list(adj.data.get("alerts") or [])
    missing = [a for a in referenced if a not in present_alert_ids]
    if missing:
        return CaseLabel(
            decision="INSUFFICIENT_EVIDENCE",
            paidAmount=None,
            ruleCodes=[],
            requiredEvidenceIds=[],
            alertIdsByRule={},
            missingEvidence=[f"alert {a}" for a in missing],
        )

    by_rule: dict[str, list[str]] = {}
    for a in alert_items:
        if a.data["alertId"] in referenced:
            by_rule.setdefault(a.data["ruleCode"], []).append(a.id)
    return CaseLabel(
        decision=adj.data["status"],
        paidAmount=adj.data["paidAmount"],
        ruleCodes=sorted(by_rule),
        requiredEvidenceIds=[adj.id],
        alertIdsByRule={k: sorted(v) for k, v in sorted(by_rule.items())},
        missingEvidence=[],
    )
