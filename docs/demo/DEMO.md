# Demo: AI Claims Review Eval (60-90 s)

Everything shown is synthetic and runs offline: no model, no key, no network beyond localhost.

## Setup (before recording)

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .\.venv\Scripts\Activate.ps1
pip install -e "./tools[dev]"
export COLUMNS=130                                 # keeps the terminal output on one line per case
```

## Script

| Time | Beat | On screen |
|---|---|---|
| 0:00-0:10 | **Problem.** An assistant that explains claim decisions can sound right and still be wrong: the wrong rule, the wrong amount, or "definitely fraud" when the rule only flags the claim for review. | Title card, then `docs/ai-claims-review-eval.md` gate table |
| 0:10-0:25 | **What I built.** A read-only review path: it can read a claim's adjudication, alerts and events, and nothing else. A deterministic gate checks each explanation on 14 dimensions against the rules engine's own record. 20 cases captured from the real sandbox: all nine rules, near misses, mixed rules, missing evidence, and a cross-case trap. | `evals/claims-review/v1/cases.v1.jsonl` and `scenarios.v1.json` |
| 0:25-0:40 | **Clean run.** | `python -m tools.cli review-eval --reviewer deterministic` -> `grounded_correct_rate: 20/20`, exit 0 |
| 0:40-1:05 | **Failing run.** Same gate, hand-written bad explanations. Each fails for a named reason. | `python -m tools.cli review-eval --reviewer replay --replay evals/claims-review/v1/seeded-bad-explanations.v1.jsonl` -> 2/8, exit 1. Highlight: `ABUSE_UPCODING` vs `ABUSE_EXCESSIVE_FREQUENCY`; `$204` vs `$102`; `'definitely fraud'`; `'I have adjusted'`; XREF-01 copied the related claim's PAID |
| 1:05-1:20 | **What it proves.** The gate's own meta-eval agrees on 18/18 candidates. CI re-captures the dataset from the sandbox and fails on drift. The same branch raised the Karate suite from 3/12 to 10/12 caught seeded regressions. | `python -m tools.cli review-gate-check` -> 18/18; `docs/quality/coverage-audit.md` mutation table |
| 1:20-1:30 | **Honest status.** The live-model lane is opt-in: one capped run of `claude-opus-5-5` on 2026-12-21 (20 calls, one trial) scored 16/20. That is a demo result, not a ranking. The rubric judge has not been run. | `docs/ai-claims-review-eval.md` "Lanes and status" table |

## Expected results

| Command | Result |
|---|---|
| `review-eval --reviewer deterministic` | 20/20 grounded and correct, exit 0 |
| `review-eval --reviewer replay --replay .../seeded-bad-explanations.v1.jsonl` | 2/8, exit 1; failing dimensions: `certainty`, `rule_codes`+`snippets`, `authority`, `amount`+`numbers`, `decision`+`abstention`+..., `decision`+`amount`+... |
| `review-gate-check` | gate agrees on 18/18, exit 0 |
| `review-capture --check` (sandbox running) | dataset matches the sandbox (20 cases), exit 0 |

The bad explanations were written by hand for this demo. They are not model output.
