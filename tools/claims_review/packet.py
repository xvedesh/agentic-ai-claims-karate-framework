"""Build review packets from existing sandbox records.

The review path is read-only by construction: ``ReadOnlyClaimsClient`` can
only log in and issue the GETs listed in ``_ALLOWED_GET``. It refuses every
other method and path, every host that is not loopback, and any base URL
with a path, query or fragment. A request hook re-checks the final URL.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable, Optional
from urllib.parse import urlparse

import httpx

from .models import EvidenceItem, PacketSource, ReviewPacket

_ALLOWED_GET = [
    re.compile(r"/health"),
    re.compile(r"/api/claims/CLM-\d{5}"),
    re.compile(r"/api/claims/CLM-\d{5}/adjudication"),
    re.compile(r"/api/claims/CLM-\d{5}/alerts"),
    re.compile(r"/api/pipeline/events"),
]
_ALLOWED_POST = {"/auth/login"}
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}

NORMALIZED_TS = "<normalized>"
# Wall-clock datetimes differ on every capture; dates of service (YYYY-MM-DD) are kept.
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


class ReviewPermissionError(PermissionError):
    pass


class ReadOnlyClaimsClient:
    """The only network capability the review path has."""

    def __init__(self, base_url: str, username: str = "user1", password: str = "password1",
                 transport: Optional[httpx.BaseTransport] = None) -> None:
        parts = urlparse(base_url)
        host = parts.hostname or ""
        if host not in _LOOPBACK:
            raise ReviewPermissionError(f"review client only talks to a local sandbox, not {host!r}")
        if parts.path not in ("", "/") or parts.query or parts.fragment or parts.params or parts.username:
            raise ReviewPermissionError(f"base URL must be scheme://host:port only, not {base_url!r}")
        self._http = httpx.Client(base_url=base_url, timeout=10.0, transport=transport,
                                  event_hooks={"request": [self._check_final_url]})
        self._username = username
        self._password = password
        self._token: Optional[str] = None

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ReadOnlyClaimsClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _login(self) -> str:
        if self._token is None:
            r = self._request("POST", "/auth/login",
                              json={"username": self._username, "password": self._password})
            r.raise_for_status()
            self._token = r.json()["accessToken"]
        return self._token

    @staticmethod
    def _allowed(method: str, path: str) -> bool:
        if method == "GET":
            return any(p.fullmatch(path) for p in _ALLOWED_GET)
        return method == "POST" and path in _ALLOWED_POST

    @classmethod
    def _check_final_url(cls, request: httpx.Request) -> None:
        if request.url.host not in _LOOPBACK or not cls._allowed(request.method, request.url.path):
            raise ReviewPermissionError(f"{request.method} {request.url} is not on the review allowlist")

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not self._allowed(method, path):
            raise ReviewPermissionError(f"{method} {path} is not on the review allowlist")
        return self._http.request(method, path, **kwargs)

    def get(self, path: str, params: Optional[dict[str, str]] = None) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._login()}"}
        return self._request("GET", path, params=params, headers=headers)

    def get_json_or_none(self, path: str, params: Optional[dict[str, str]] = None) -> Optional[Any]:
        r = self.get(path, params=params)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()


def packet_id_for(case_id: str) -> str:
    """Opaque packet id, so a case name like ABUSE-FREQ-01 never reaches a reviewer."""
    return "PKT-" + hashlib.sha256(f"claims-review/v1/{case_id}".encode()).hexdigest()[:10].upper()


def normalize(value: Any) -> Any:
    """Blank wall-clock datetimes and drop ``_``-prefixed seed notes (they can state the answer)."""
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items() if not k.startswith("_")}
    if isinstance(value, str) and _DATETIME.match(value):
        return NORMALIZED_TS
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def build_packet(
    *,
    packet_id: str,
    scenario: str,
    claim: Optional[dict[str, Any]],
    adjudication: Optional[dict[str, Any]],
    alerts: Iterable[dict[str, Any]],
    events: Iterable[dict[str, Any]],
    related_claims: Iterable[dict[str, Any]] = (),
    withheld: Iterable[str] = (),
    source_kind: str = "sandbox-capture",
) -> ReviewPacket:
    if claim is None:
        raise ValueError("a packet needs the claim record")
    withheld = list(withheld)
    ev: list[EvidenceItem] = [EvidenceItem(id=f"{packet_id}#CLAIM", kind="claim", data=normalize(claim))]
    if adjudication is not None and "adjudication" not in withheld:
        ev.append(EvidenceItem(id=f"{packet_id}#ADJ", kind="adjudication", data=normalize(adjudication)))
    if "alerts" not in withheld:
        for a in alerts:
            ev.append(EvidenceItem(id=f"{packet_id}#{a['alertId']}", kind="alert", data=normalize(a)))
    if "events" not in withheld:
        for e in events:
            ev.append(EvidenceItem(id=f"{packet_id}#{e['eventId']}", kind="event", data=normalize(e)))
    for rc in related_claims:
        ev.append(EvidenceItem(id=f"{packet_id}#REL-{rc['claimId']}", kind="related-claim",
                               data=normalize(rc)))
    return ReviewPacket(
        packetId=packet_id,
        claimId=claim["claimId"],
        source=PacketSource(kind=source_kind, scenario=scenario, withheld=withheld),
        evidence=ev,
    )


def fetch_packet(client: ReadOnlyClaimsClient, claim_id: str, *, packet_id: str, scenario: str,
                 related_claim_ids: Iterable[str] = (), withheld: Iterable[str] = ()) -> ReviewPacket:
    claim = client.get_json_or_none(f"/api/claims/{claim_id}")
    adjudication = client.get_json_or_none(f"/api/claims/{claim_id}/adjudication")
    alerts = (client.get_json_or_none(f"/api/claims/{claim_id}/alerts") or {}).get("items", [])
    events = (client.get_json_or_none("/api/pipeline/events", params={"claimId": claim_id}) or {}).get("items", [])
    related = [r for r in (client.get_json_or_none(f"/api/claims/{rid}") for rid in related_claim_ids) if r]
    return build_packet(packet_id=packet_id, scenario=scenario, claim=claim, adjudication=adjudication,
                        alerts=alerts, events=events, related_claims=related, withheld=withheld)
