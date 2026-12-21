"""Typer commands for the claims review eval, mounted by tools/cli.py."""

from __future__ import annotations

import difflib
import json
import os
from pathlib import Path
from typing import Optional

import typer

from tools.agents._common import llm, printer
from tools.agents._common.paths import REPORTS_DIR, ensure_dir, safe_rel

from . import capture as capture_mod
from .gate import check
from .labels import derive_label
from .packet import ReadOnlyClaimsClient, fetch_packet, packet_id_for
from .reviewers import DeterministicReviewer, LiveReviewer, ReplayReviewer
from .runner import CASES_PATH, GATE_CHECK_PATH, load_cases, run_eval, run_gate_check, scorecard_markdown

OUT_DIR = REPORTS_DIR / "claims-review"


def _base_url(base_url: Optional[str]) -> str:
    return base_url or os.getenv("BASE_URL", "http://localhost:3000")


def _write(name: str, payload: dict, md: Optional[str] = None) -> Path:
    ensure_dir(OUT_DIR)
    path = OUT_DIR / f"{name}.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if md is not None:
        (OUT_DIR / f"{name}.md").write_text(md, encoding="utf-8")
    return path


def register(app: typer.Typer) -> None:
    @app.command("review")
    def review(
        claim_id: str = typer.Argument(..., help="Claim to explain, e.g. CLM-00101."),
        base_url: Optional[str] = typer.Option(None, help="Local sandbox URL (default: $BASE_URL)."),
        live: bool = typer.Option(False, help="Use the configured LLM provider (opt-in, billed)."),
    ) -> None:
        """Explain one adjudicated claim from a running local sandbox (read-only)."""
        with ReadOnlyClaimsClient(_base_url(base_url)) as ro:
            if ro.get_json_or_none(f"/api/claims/{claim_id}") is None:
                printer.fail(f"{claim_id} is not in the sandbox at {_base_url(base_url)}")
                raise typer.Exit(code=2)
            packet = fetch_packet(ro, claim_id, packet_id=packet_id_for(f"ad-hoc/{claim_id}"), scenario="ad-hoc")
        reviewer = LiveReviewer(max_calls=1) if live else DeterministicReviewer()
        out = reviewer.review(claim_id, packet)
        if out.error:
            printer.fail(f"provider: {out.error}")
            raise typer.Exit(code=1)
        g = check(out.raw, packet, derive_label(packet))
        try:
            shown = json.loads(out.raw) if isinstance(out.raw, str) else out.raw
            print(json.dumps(shown, indent=2))
        except json.JSONDecodeError:
            print(out.raw)
        (printer.ok if g.passed else printer.fail)(
            f"gate: {'grounded and consistent with the adjudication' if g.passed else g.reasons}")
        raise typer.Exit(code=0 if g.passed else 1)

    @app.command("review-eval")
    def review_eval(
        reviewer: str = typer.Option("deterministic", help="deterministic | replay | live"),
        replay: Optional[Path] = typer.Option(None, help="JSONL of recorded outputs (reviewer=replay)."),
        max_calls: int = typer.Option(0, help="Live lane: hard cap on provider calls (required)."),
        max_tokens: int = typer.Option(8000, help="Live lane: max output tokens per call."),
        cases: Path = typer.Option(CASES_PATH, help="Versioned dataset."),
        name: Optional[str] = typer.Option(None, help="Report name under reports/claims-review/."),
    ) -> None:
        """Run a reviewer over the dataset; exit 1 if any reviewed case fails the gate."""
        lanes = {"deterministic (template, offline)": "not run", "replay (recorded outputs, offline)": "not run",
                 "live model": "not run: opt-in, needs LLM_ENABLED=true and --max-calls"}
        if reviewer == "deterministic":
            rv = DeterministicReviewer()
            lanes["deterministic (template, offline)"] = "run"
        elif reviewer == "replay":
            if replay is None:
                raise typer.BadParameter("--replay is required for reviewer=replay")
            rv = ReplayReviewer(replay)
            lanes["replay (recorded outputs, offline)"] = f"run: {replay.name}"
        elif reviewer == "live":
            if max_calls <= 0:
                raise typer.BadParameter("live runs need an explicit --max-calls budget")
            try:
                rv = LiveReviewer(max_calls=max_calls, max_tokens=max_tokens)
            except llm.LLMDisabled as e:
                printer.fail(str(e))
                raise typer.Exit(code=2)
            lanes["live model"] = f"run: {rv.cfg.provider}/{rv.cfg.model}, max {max_calls} calls"
        else:
            raise typer.BadParameter(f"unknown reviewer {reviewer}")
        sc = run_eval(rv, load_cases(cases), cases_path=cases, lanes=lanes)
        report = name or f"scorecard-{reviewer}"
        path = _write(report, sc, scorecard_markdown(sc))
        pm = sc["primaryMetric"]
        printer.info(f"{pm['name']}: {pm['k']}/{pm['n']}  (Wilson 95% {pm['wilson95'][0]:.2f}-{pm['wilson95'][1]:.2f})")
        for r in sc["cases"]:
            if r["status"] == "fail":
                printer.fail(f"{r['caseId']:<18} {', '.join(r['failing'])}: "
                             + "; ".join(f"{v}" for v in r["reasons"].values())[:200])
            elif r["status"] == "pass":
                printer.ok(f"{r['caseId']:<18} grounded and correct")
        printer.info(f"scorecard: {safe_rel(path)} (+ .md)")
        failed = [r for r in sc["cases"] if r["status"] == "fail"]
        raise typer.Exit(code=1 if failed or pm["n"] == 0 else 0)

    @app.command("review-gate-check")
    def review_gate_check(
        candidates: Path = typer.Option(GATE_CHECK_PATH, help="Gate meta-eval candidates."),
    ) -> None:
        """Check the gate itself: known-good outputs pass, known-bad fail for the named reason."""
        res = run_gate_check(load_cases(), candidates)
        path = _write("gate-check", res)
        for r in res["rows"]:
            (printer.ok if r["agrees"] else printer.fail)(
                f"{r['id']} {r['description'][:60]:<60} expected {'pass' if r['expectPass'] else 'fail'}"
                f" -> gate {'pass' if r['gatePassed'] else 'fail ' + ','.join(r['failing'])}")
        printer.info(f"gate agrees on {res['agree']}/{res['candidates']}; report {safe_rel(path)}")
        raise typer.Exit(code=0 if res["allAgree"] else 1)

    @app.command("review-capture")
    def review_capture(
        base_url: Optional[str] = typer.Option(None, help="Local sandbox URL (default: $BASE_URL)."),
        check_only: bool = typer.Option(False, "--check", help="Recapture and fail on any drift."),
    ) -> None:
        """Rebuild evals/claims-review/v1/cases.v1.jsonl from the real sandbox."""
        fresh = capture_mod.serialize(capture_mod.capture_all(_base_url(base_url)))
        if check_only:
            current = CASES_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
            if current == fresh:
                printer.ok(f"dataset matches the sandbox ({len(fresh.splitlines())} cases)")
                raise typer.Exit(code=0)
            diff = list(difflib.unified_diff(current.splitlines(), fresh.splitlines(), "committed", "sandbox",
                                             lineterm="", n=0))
            printer.fail(f"dataset drift: {len(diff)} diff lines; rerun review-capture and review the change")
            print("\n".join(d[:300] for d in diff[:20]))
            raise typer.Exit(code=1)
        CASES_PATH.write_text(fresh, encoding="utf-8", newline="\n")
        printer.ok(f"wrote {safe_rel(CASES_PATH)} ({len(fresh.splitlines())} cases)")

    @app.command("review-judge")
    def review_judge(
        max_calls: int = typer.Option(0, help="Hard cap on judge calls (required)."),
    ) -> None:
        """Advisory rubric judge on the calibration and held-out sets (live only)."""
        from . import judge

        if not llm.is_llm_enabled() or max_calls <= 0:
            printer.warn("judge lane not run: it needs LLM_ENABLED=true and --max-calls. "
                         "The deterministic gate is the quality gate; the judge is advisory.")
            raise typer.Exit(code=0)
        res = judge.run_live(max_calls=max_calls)
        path = _write("judge-calibration", res)
        printer.info(f"judge agreement {res['calibration']['agreement']}; report {safe_rel(path)}")
