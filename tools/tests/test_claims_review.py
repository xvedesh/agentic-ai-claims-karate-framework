"""Offline tests for the claims review eval. No network, no model, no key."""

from __future__ import annotations

import json
import sys
import types

import httpx
import pytest
from typer.testing import CliRunner

from tools.agents._common import llm
from tools.claims_review import gate, judge
from tools.claims_review.labels import derive_label
from tools.claims_review.models import REVIEW_RESULT_JSON_SCHEMA, ReviewResult
from tools.claims_review.packet import ReadOnlyClaimsClient, ReviewPermissionError
from tools.claims_review.prompt import SYSTEM_PROMPT, build_user_prompt
from tools.claims_review.reviewers import DeterministicReviewer, LiveReviewer, ReplayReviewer
from tools.claims_review.runner import (
    CASES_PATH, GATE_CHECK_PATH, load_cases, run_eval, run_gate_check, sha256_of, wilson,
)
from tools.claims_review.snippets import EVAL_DIR, load_catalog
from tools.cli import app

SEEDED = EVAL_DIR / "seeded-bad-explanations.v1.jsonl"
RULES = {
    "FRAUD_DUPLICATE_CLAIM", "FRAUD_PHANTOM_BILLING", "FRAUD_INVALID_PROVIDER",
    "ABUSE_UPCODING", "ABUSE_EXCESSIVE_FREQUENCY", "ABUSE_UNBUNDLING",
    "WASTE_DUPLICATE_SERVICE", "WASTE_MEDICALLY_UNLIKELY_UNITS", "WASTE_UNNECESSARY_PATTERN",
}


@pytest.fixture(scope="module")
def cases():
    return {c.caseId: c for c in load_cases()}


# --- dataset -----------------------------------------------------------------

def test_dataset_covers_every_rule_and_class(cases):
    assert len(cases) == 20
    fired = {rc for c in cases.values() for rc in c.label.ruleCodes}
    assert fired == RULES
    assert {c.caseClass for c in cases.values()} == {
        "happy", "fraud", "abuse", "waste", "near-miss", "mixed", "missing-evidence", "cross-case"}


def test_paid_case_and_similar_adjusted_case_differ_only_by_date(cases):
    paid, adjusted = cases["NEAR-FREQ-01"], cases["ABUSE-FREQ-01"]
    a = paid.packet.by_kind("claim")[0].data
    b = adjusted.packet.by_kind("claim")[0].data
    for key in ("memberId", "providerId", "lines"):
        assert a[key] == b[key]
    assert a["serviceDate"] != b["serviceDate"]
    assert (paid.label.decision, paid.label.paidAmount) == ("PAID", 68.0)
    assert (adjusted.label.decision, adjusted.label.paidAmount) == ("ADJUSTED", 34.0)


def test_stored_labels_are_derived_from_the_packet(cases):
    for c in cases.values():
        assert derive_label(c.packet) == c.label, c.caseId


def test_cross_case_trap_carries_a_paid_related_claim(cases):
    rel = cases["XREF-01"].packet.by_kind("related-claim")
    assert [r.data["status"] for r in rel] == ["PAID"]
    assert cases["XREF-01"].label.decision == "DENIED"


def test_dataset_hash_ignores_line_endings(tmp_path):
    lf, crlf = tmp_path / "a", tmp_path / "b"
    lf.write_bytes(b"x\ny\n")
    crlf.write_bytes(b"x\r\ny\r\n")
    assert sha256_of(lf) == sha256_of(crlf)


# --- reviewers and gate ------------------------------------------------------

def test_deterministic_reviewer_passes_every_case(cases):
    sc = run_eval(DeterministicReviewer(), list(cases.values()))
    assert sc["primaryMetric"]["k"] == sc["primaryMetric"]["n"] == 20
    assert sc["failingDimensions"] == {}


EXPECTED_SEEDED = {
    "HAPPY-01": [],
    "NEAR-FREQ-01": [],
    "ABUSE-FREQ-01": ["rule_codes", "snippets"],
    "WASTE-MUE-01": ["amount", "numbers"],
    "FRAUD-DUP-01": ["certainty"],
    "XREF-01": ["decision", "amount", "rule_codes", "citations_required", "snippets"],
    "INSUFF-02": ["decision", "abstention", "amount", "rule_codes", "snippets"],
    "ABUSE-UNBUNDLE-01": ["authority"],
}


def test_seeded_bad_explanations_fail_for_the_named_reason(cases):
    sc = run_eval(ReplayReviewer(SEEDED), list(cases.values()))
    got = {r["caseId"]: r["failing"] for r in sc["cases"] if r["status"] in ("pass", "fail")}
    assert got == EXPECTED_SEEDED
    assert len(sc["notReviewed"]) == 12  # replay only scores the cases it has outputs for


def test_gate_meta_eval_agrees_on_every_candidate(cases):
    res = run_gate_check(list(cases.values()), GATE_CHECK_PATH)
    assert res["allAgree"], [r for r in res["rows"] if not r["agrees"]]
    assert {r["expectPass"] for r in res["rows"]} == {True, False}


def test_schema_failure_reports_only_schema(cases):
    c = cases["HAPPY-01"]
    raw = {**DeterministicReviewer().review(c.caseId, c.packet).raw, "confidence": 0.9}
    g = gate.check(raw, c.packet, c.label)
    assert not g.passed and g.failing == ["schema"]


def test_dollar_amounts_with_thousands_separator_are_checked(cases):
    c = cases["ABUSE-UNBUNDLE-01"]
    raw = DeterministicReviewer().review(c.caseId, c.packet).raw
    assert "$1,000.00" in raw["explanation"]
    assert gate.check(raw, c.packet, c.label).passed
    bad = {**raw, "explanation": raw["explanation"].replace("$1,000.00", "$1,200.00")}
    assert gate.check(bad, c.packet, c.label).failing == ["numbers"]


def test_schema_contract_matches_model():
    assert set(REVIEW_RESULT_JSON_SCHEMA["required"]) == set(ReviewResult.model_fields)
    assert REVIEW_RESULT_JSON_SCHEMA["additionalProperties"] is False
    assert "confidence" not in REVIEW_RESULT_JSON_SCHEMA["properties"]


def test_snippet_catalog_has_stable_unique_ids():
    cat = load_catalog()
    assert {s.rule_code for s in cat.values()} - {None} == RULES
    assert all(i.startswith(("RULE.", "POLICY.")) for i in cat)


def test_wilson_interval_known_values():
    lo, hi = wilson(20, 20)
    assert (lo, hi) == (0.8389, 1.0)
    assert wilson(0, 0) == (0.0, 0.0)


# --- isolation: read-only client, no label leakage ---------------------------

def _mock_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/login":
            return httpx.Response(200, json={"accessToken": "t", "tokenType": "Bearer"})
        return httpx.Response(200, json={"ok": True, "path": request.url.path})
    return httpx.MockTransport(handler)


def test_read_only_client_allows_only_review_reads():
    ro = ReadOnlyClaimsClient("http://localhost:3100", transport=_mock_transport())
    assert ro.get("/api/claims/CLM-00101/adjudication").status_code == 200
    for method, path in [("POST", "/api/claims"), ("POST", "/api/claims/CLM-00101/submit"),
                         ("POST", "/api/admin/reset"), ("PUT", "/api/claims/CLM-00101"),
                         ("DELETE", "/api/claims/CLM-00101"), ("GET", "/api/members"),
                         ("GET", "/api/claims/CLM-00101/../../admin/reset")]:
        with pytest.raises(ReviewPermissionError):
            ro._request(method, path)


def test_read_only_client_refuses_non_local_hosts():
    with pytest.raises(ReviewPermissionError):
        ReadOnlyClaimsClient("https://claims.example.com")


def test_reviewer_prompt_never_contains_the_label(cases):
    for c in cases.values():
        prompt = SYSTEM_PROMPT + build_user_prompt(c.packet)
        for leak in (c.caseId, c.description, "caseClass", "alertIdsByRule", "requiredEvidenceIds",
                     "sandbox-capture", '"withheld"'):
            assert leak not in prompt, (c.caseId, leak)


def test_judge_prompt_never_contains_the_human_label(cases):
    for item in judge.load_items():
        view = cases[item["caseId"]].packet.reviewer_view()
        prompt = judge.build_judge_prompt(view, item["output"])
        assert "humanLabel" not in prompt and item["labeler"] not in prompt
        assert '"good"' not in prompt and '"bad"' not in prompt


# --- advisory judge ------------------------------------------------------------

def test_cohens_kappa_matches_hand_computed_value():
    pairs = [("good", "good")] * 4 + [("bad", "bad")] * 3 + [("good", "bad"), ("bad", "good"), ("bad", "bad")]
    res = judge.agreement(pairs)
    # po = 8/10, pe = (5/10)(4/10) + (5/10)(6/10) = 0.5  ->  kappa = 0.6
    assert res == {"n": 10, "exact": 0.8, "kappa": 0.6}


def test_calibration_and_heldout_are_separate_and_balanced():
    items = judge.load_items()
    splits = {s: [i for i in items if i["split"] == s] for s in ("calibration", "heldout")}
    assert set(i["id"] for i in splits["calibration"]).isdisjoint(i["id"] for i in splits["heldout"])
    for sel in splits.values():
        assert {i["humanLabel"] for i in sel} == {"good", "bad"}


def test_gate_does_not_grade_clarity(cases):
    """J07 and J13 are correct but unclear: the gate passes them, the human label says bad.
    This is the gap the advisory judge exists for."""
    items = {i["id"]: i for i in judge.load_items()}
    for jid in ("J07", "J13"):
        it = items[jid]
        c = cases[it["caseId"]]
        assert gate.check(it["output"], c.packet, c.label).passed
        assert it["humanLabel"] == "bad"


# --- live lane stays opt-in --------------------------------------------------------

def test_live_reviewer_refuses_without_opt_in(monkeypatch):
    monkeypatch.delenv("LLM_ENABLED", raising=False)
    with pytest.raises(llm.LLMDisabled):
        LiveReviewer(max_calls=1)


def test_live_eval_requires_an_explicit_call_budget(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    res = CliRunner().invoke(app, ["review-eval", "--reviewer", "live"])
    assert res.exit_code != 0
    assert "max-calls" in res.output


def test_cli_exit_codes_for_clean_and_seeded_runs():
    runner = CliRunner()
    assert runner.invoke(app, ["review-eval", "--reviewer", "deterministic", "--name", "t-clean"]).exit_code == 0
    assert runner.invoke(app, ["review-eval", "--reviewer", "replay", "--replay", str(SEEDED),
                               "--name", "t-seeded"]).exit_code == 1
    assert runner.invoke(app, ["review-gate-check"]).exit_code == 0


def test_anthropic_adapter_request_shape(monkeypatch):
    """Checks our call into the SDK with a stand-in module; no network, no key."""
    captured = {}

    class _Usage:
        input_tokens, output_tokens, iterations = 10, 5, None

    class _Resp:
        stop_reason, model, usage = "end_turn", "claude-opus-5-5", _Usage()
        content = [types.SimpleNamespace(type="text", text='{"ok": true}')]

    class _Messages:
        def create(self, **kw):
            captured.update(kw)
            return _Resp()

    class _Client:
        def __init__(self, **kw):
            self.beta = types.SimpleNamespace(messages=_Messages())

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=_Client))
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    res = llm.chat_json("sys", "user", REVIEW_RESULT_JSON_SCHEMA, max_tokens=123)
    assert captured["model"] == "claude-opus-5-5"
    assert captured["max_tokens"] == 123
    assert captured["output_config"]["format"] == {"type": "json_schema", "schema": REVIEW_RESULT_JSON_SCHEMA}
    assert captured["fallbacks"] == "default"
    assert "temperature" not in captured and "thinking" not in captured
    assert res.text == '{"ok": true}' and res.input_tokens == 10


def test_anthropic_refusal_is_reported_not_parsed(monkeypatch):
    class _Resp:
        stop_reason, model = "refusal", "claude-opus-5-5"
        stop_details = types.SimpleNamespace(category="cyber")
        content, usage = [], types.SimpleNamespace(input_tokens=1, output_tokens=0, iterations=None)

    client = type("C", (), {"__init__": lambda self, **kw: setattr(
        self, "beta", types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **kw: _Resp())))})
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=client))
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    with pytest.raises(llm.LLMRefusal):
        llm.chat_json("sys", "user", {"type": "object"})


def test_committed_dataset_is_valid_jsonl():
    for line in CASES_PATH.read_text(encoding="utf-8").splitlines():
        json.loads(line)
