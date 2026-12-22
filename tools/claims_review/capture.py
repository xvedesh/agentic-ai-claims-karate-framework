"""Capture eval cases from the real sandbox.

Fixture setup (reset, create, submit) goes through ``SandboxFixtureClient``.
The packet itself is then read through the read-only review client, exactly
as the review path would see it. ``--check`` recaptures and fails on drift,
so a rules or API change cannot silently stale the dataset.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from .labels import derive_label
from .models import EvalCase
from .packet import ReadOnlyClaimsClient, ReviewPermissionError, fetch_packet, packet_id_for
from .snippets import EVAL_DIR

SCENARIOS_PATH = EVAL_DIR / "scenarios.v1.json"
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class SandboxFixtureClient:
    """Write access for fixture setup only. Never used by a reviewer."""

    def __init__(self, base_url: str) -> None:
        if (urlparse(base_url).hostname or "") not in _LOOPBACK:
            raise ReviewPermissionError("fixture capture only runs against a local sandbox")
        self.http = httpx.Client(base_url=base_url, timeout=10.0)
        r = self.http.post("/auth/login", json={"username": "user1", "password": "password1"})
        r.raise_for_status()
        self.http.headers["Authorization"] = f"Bearer {r.json()['accessToken']}"

    def close(self) -> None:
        self.http.close()

    def post(self, path: str, body: Optional[dict[str, Any]] = None, expect: int = 200) -> dict[str, Any]:
        r = self.http.post(path, json=body or {})
        if r.status_code != expect:
            raise RuntimeError(f"POST {path} -> {r.status_code} (expected {expect}): {r.text[:300]}")
        return r.json() if r.content else {}


def _resolve(value: Any, refs: dict[str, str]) -> Any:
    if isinstance(value, str) and value.startswith("$"):
        return refs[value[1:]]
    if isinstance(value, dict):
        return {k: _resolve(v, refs) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, refs) for v in value]
    return value


def capture_case(fx: SandboxFixtureClient, base_url: str, sc: dict[str, Any]) -> EvalCase:
    fx.post("/api/admin/reset")
    refs: dict[str, str] = {}
    for step in sc["steps"]:
        op = step["op"]
        if op == "encounter":
            refs[step["as"]] = fx.post("/api/encounters", _resolve(step["body"], refs), 201)["encounterId"]
        elif op == "claim":
            refs[step["as"]] = fx.post("/api/claims", _resolve(step["body"], refs), 201)["claimId"]
        elif op == "submit":
            fx.post(f"/api/claims/{_resolve(step['claim'], refs)}/submit")
        else:
            raise ValueError(f"{sc['caseId']}: unknown step {op}")
    claim_id = _resolve(sc["target"], refs)
    with ReadOnlyClaimsClient(base_url) as ro:
        packet = fetch_packet(ro, claim_id, packet_id=packet_id_for(sc["caseId"]), scenario=sc["caseId"],
                              related_claim_ids=sc.get("related", []), withheld=sc.get("withheld", []))
    label = derive_label(packet)
    exp = sc["expect"]
    if label.decision != exp["decision"] or label.ruleCodes != sorted(exp.get("ruleCodes", [])):
        raise RuntimeError(f"{sc['caseId']}: sandbox gave {label.decision} {label.ruleCodes}, "
                           f"scenario expects {exp['decision']} {sorted(exp.get('ruleCodes', []))}")
    return EvalCase(caseId=sc["caseId"], caseClass=sc["caseClass"], description=sc["description"],
                    packet=packet, label=label)


def capture_all(base_url: str, scenarios_path: Path = SCENARIOS_PATH) -> list[EvalCase]:
    scenarios = json.loads(scenarios_path.read_text(encoding="utf-8"))["scenarios"]
    fx = SandboxFixtureClient(base_url)
    try:
        cases = [capture_case(fx, base_url, sc) for sc in scenarios]
        fx.post("/api/admin/reset")
        return cases
    finally:
        fx.close()


def serialize(cases: list[EvalCase]) -> str:
    return "".join(json.dumps(c.model_dump(mode="json"), sort_keys=True) + "\n" for c in cases)
