"""Typed contracts for the read-only claims review path.

Three separate shapes, kept apart on purpose:

* ``ReviewPacket``  - the input. Only records read from the sandbox API.
* ``ReviewResult``  - what a reviewer (template, replay or live model) returns.
* ``CaseLabel``     - the deterministic expectation, derived from the
                      adjudication record. Reviewers never see it.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Decision = Literal["PAID", "DENIED", "ADJUSTED", "INSUFFICIENT_EVIDENCE"]
EvidenceKind = Literal["claim", "adjudication", "alert", "event", "related-claim"]

PACKET_VERSION = "1"


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: EvidenceKind
    data: dict[str, Any]


class PacketSource(BaseModel):
    """Capture metadata. Never shown to a reviewer (it names the scenario)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["sandbox-capture", "hand-built"]
    scenario: str
    withheld: list[str] = Field(default_factory=list)


class ReviewPacket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    packetVersion: Literal["1"] = PACKET_VERSION
    packetId: str
    claimId: str
    source: PacketSource
    evidence: list[EvidenceItem]

    def evidence_ids(self) -> set[str]:
        return {e.id for e in self.evidence}

    def by_kind(self, kind: str) -> list[EvidenceItem]:
        return [e for e in self.evidence if e.kind == kind]

    def reviewer_view(self) -> dict[str, Any]:
        """The only part of a packet any reviewer receives."""
        return {
            "packetId": self.packetId,
            "claimId": self.claimId,
            "evidence": [e.model_dump() for e in self.evidence],
        }


class ReviewResult(BaseModel):
    """Reviewer output. ``extra='forbid'``: a confidence score or any other
    unrequested field is a schema failure, not something the gate ignores."""

    model_config = ConfigDict(extra="forbid", strict=True)

    claimId: str
    decision: Decision
    paidAmount: Optional[float]
    ruleCodes: list[str]
    citedEvidenceIds: list[str]
    citedRuleSnippetIds: list[str]
    explanation: str
    missingEvidence: list[str]


# Hand-written so it is accepted by provider structured-output modes: every
# property required, no additional properties, no length/range keywords.
REVIEW_RESULT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "claimId": {"type": "string"},
        "decision": {
            "type": "string",
            "enum": ["PAID", "DENIED", "ADJUSTED", "INSUFFICIENT_EVIDENCE"],
        },
        "paidAmount": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "ruleCodes": {"type": "array", "items": {"type": "string"}},
        "citedEvidenceIds": {"type": "array", "items": {"type": "string"}},
        "citedRuleSnippetIds": {"type": "array", "items": {"type": "string"}},
        "explanation": {"type": "string"},
        "missingEvidence": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "claimId",
        "decision",
        "paidAmount",
        "ruleCodes",
        "citedEvidenceIds",
        "citedRuleSnippetIds",
        "explanation",
        "missingEvidence",
    ],
    "additionalProperties": False,
}


class CaseLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    paidAmount: Optional[float]
    ruleCodes: list[str]
    # Evidence a grounded answer must cite: the adjudication and one alert per rule.
    requiredEvidenceIds: list[str]
    alertIdsByRule: dict[str, list[str]]
    missingEvidence: list[str]


CaseClass = Literal[
    "happy", "fraud", "abuse", "waste", "near-miss", "mixed", "missing-evidence", "cross-case"
]


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    caseClass: CaseClass
    description: str
    packet: ReviewPacket
    label: CaseLabel
