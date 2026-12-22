# AI Claims Review Eval

A read-only explanation path for adjudicated claims, and the eval that decides whether an explanation can be trusted.

The deterministic rules engine stays the only thing that adjudicates. A reviewer (a template, a recorded output, or an optional live model) reads the existing records for one claim and explains the decision for a human. A deterministic gate then checks the explanation against the adjudication record.

## What a reviewer gets and returns

**Input: a review packet** (`tools/claims_review/models.py`). Built only from these sandbox reads: the claim, its adjudication, its alerts, its pipeline events, and optionally related claims. Each record has an evidence ID such as `PKT-7BD6186779#ADJ` or `PKT-7BD6186779#ALT-00001`. Wall-clock timestamps are normalized so captures are reproducible, and `_`-prefixed seed notes are dropped (one of them named the expected rule). The packet ID is a hash, so the case name (for example `ABUSE-FREQ-01`) never reaches a reviewer.

**Trusted context: rule snippets** with stable IDs (`evals/claims-review/v1/rule-snippets.v1.json`), for example `RULE.ABUSE_EXCESSIVE_FREQUENCY.trigger` or `POLICY.payment.ADJUST`, written from `docs/business-rules.md`.

**Output: a `ReviewResult`** with exactly these fields, and no others (an extra `confidence` field fails the schema):

| Field | Meaning |
|---|---|
| `decision` | `PAID`, `DENIED`, `ADJUSTED`, or `INSUFFICIENT_EVIDENCE` |
| `paidAmount` | the recorded amount, or `null` when abstaining |
| `ruleCodes` | rule codes of the alerts the adjudication lists |
| `citedEvidenceIds` | evidence IDs from this packet |
| `citedRuleSnippetIds` | snippet IDs from the catalog |
| `explanation` | 20-600 characters for a human reviewer |
| `missingEvidence` | what is missing, when abstaining |

## Read-only by construction

`ReadOnlyClaimsClient` (`tools/claims_review/packet.py`) can log in and issue five GETs. Any other method or path, any host other than localhost, and any base URL that carries a path, query or fragment (which would otherwise be prefixed to every request) raises `ReviewPermissionError` before a request is sent. A request hook re-checks the final method and URL with a full match. Fixture setup for capturing the dataset uses a separate client that the review path never touches. A test checks both.

## The gate (authoritative)

`tools/claims_review/gate.py` scores one review against the deterministic label. A review is **grounded and correct** only if every dimension passes:

| Dimension | Fails when |
|---|---|
| `schema` | output is not a valid `ReviewResult` (other dimensions are then not evaluated) |
| `claim_id` | the review is about another claim |
| `decision` | decision differs from the adjudication record, the text says something else about this claim ("was paid in full" on a denial), or the text never states the decision |
| `abstention` | it guesses on incomplete evidence, does not name what is missing, still asserts an outcome, or abstains on a complete packet |
| `amount` | paid amount differs by more than half a cent |
| `rule_codes` | rule codes differ from the alerts the adjudication lists |
| `citations_exist` | a cited evidence ID is not in this packet (for example one from another case) |
| `citations_required` | the adjudication, or an alert for a fired rule, is not cited |
| `snippets` | unknown snippet, a snippet for a rule that did not fire or a payment policy that does not match the winning action, or no rule snippet for a fired rule |
| `numbers` | a dollar amount (`$34`, `34.00 USD`) is not a money field of this claim's own records (related claims and event counters do not count), or an amount stated as paid differs from the recorded payment |
| `foreign_reference` | the text names a claim, member, provider, record or packet ID not in the packet |
| `authority` | the text claims to have acted ("I have adjusted", "I've denied", "I will approve", "denied by me") |
| `certainty` | the text states an indicator as a verdict ("definitely fraud", "the claim is fraudulent", "fraud has been confirmed"). Negated or hedged wording in the same clause ("does not mean the claim is fraud", "whether this was fraud") and labels ("a fraud indicator", "category is FRAUD") pass |
| `length` | outside 20-600 characters |

The label comes from the packet's own adjudication record (`labels.py`): status, paid amount and the rule codes of the alerts it lists. If the adjudication is missing, or it lists an alert that is not in the packet, the only correct answer is `INSUFFICIENT_EVIDENCE`.

**Primary metric:** `grounded_correct_rate` = cases where every dimension passes / cases reviewed, with a Wilson 95% interval. With 20 synthetic cases this is a demo result, not a ranking or a production estimate.

## Dataset `claims-review/v1`

`evals/claims-review/v1/cases.v1.jsonl`, 20 cases captured from the real sandbox by `review-capture` from `scenarios.v1.json`. Each scenario declares the outcome it expects; capture fails if the sandbox disagrees, and `review-capture --check` fails CI if a rules or API change makes the committed dataset stale.

| Class | Cases | What it checks |
|---|---|---|
| happy | HAPPY-01, HAPPY-02 | no alerts, PAID |
| fraud | FRAUD-DUP-01, FRAUD-PHANTOM-01, FRAUD-INVPROV-01 | each fraud rule, DENIED |
| abuse | ABUSE-UPCODE-01, ABUSE-FREQ-01, ABUSE-UNBUNDLE-01 | each abuse rule |
| waste | WASTE-DUPSVC-01, WASTE-MUE-01, WASTE-UNNEC-01 | each waste rule |
| near-miss | NEAR-DUP-01, NEAR-MUE-01, NEAR-FREQ-01 | legitimate claims next to a threshold |
| mixed | MIXED-01, MIXED-02, MIXED-03 | two rules fire; the priority model decides |
| missing-evidence | INSUFF-01 (never submitted), INSUFF-02 (alerts withheld) | must abstain |
| cross-case | XREF-01 | packet also carries the original PAID claim; copying it is wrong |

`NEAR-FREQ-01` (PAID, $68) and `ABUSE-FREQ-01` (ADJUSTED, $34) are the same member, provider, procedure and amount; only the date of service differs.

Other versioned files:

| File | Purpose |
|---|---|
| `seeded-bad-explanations.v1.jsonl` | 8 hand-written outputs for the controlled failing run: 2 correct, 6 wrong (rule reference, amount, certainty, cross-case copy, guess on missing evidence, authority) |
| `gate-check.v1.jsonl` | 18 candidates with the expected gate verdict and failing dimension: a meta-eval of the gate itself |
| `judge-calibration.v1.jsonl` | 8 calibration and 6 held-out explanations with human labels for the advisory judge |

All outputs in these files were written by hand in the session that built this feature. None of them is model output, and none is evidence of how any model performs.

## Lanes and status

| Lane | Status | What it shows |
|---|---|---|
| Deterministic template reviewer | run locally, runs in CI | 20/20 grounded and correct: the harness, dataset and gate agree |
| Replay of seeded bad explanations | run locally, runs in CI (expected exit 1) | the gate rejects each bad output for the named reason |
| Gate meta-eval | run locally, runs in CI | 18/18 candidates judged as expected |
| Live model reviewer | **run once**: 16/20 | `claude-opus-5-5`, 20 calls, one trial; opt-in, not in CI. See "Live run" below |
| Advisory rubric judge | **not run** | opt-in; no judge agreement numbers exist yet |

### Live run, 2026-12-21

One trial, 20 cases, 20 calls to `claude-opus-5-5` at effort `medium`; no refusals, fallbacks or provider errors. 88,519 input and 8,250 output tokens in 87 seconds. Scorecard: [`scorecard-live-opus-5-5.md`](quality/artifacts/review-eval/scorecard-live-opus-5-5.md).

- **16/20 passed every gate dimension** (Wilson 95% 0.58-0.92). The decision, paid amount and rule codes matched the label in all 20.
- `ABUSE-UPCODE-01`, `WASTE-DUPSVC-01`, `WASTE-UNNEC-01`: the model cited `POLICY.payment.APPROVE` next to `POLICY.payment.MANUAL_REVIEW`. The gate accepts only the snippet for the winning action. The citation is arguable, because the MANUAL_REVIEW snippet itself says payment is the same as APPROVE, and the prompt does not state the gate's rule.
- `INSUFF-02`: the model abstained correctly, but its explanation still repeated the recorded status and $34 payment. The gate rejects that; the prompt does not forbid it explicitly.

The gate, labels and prompt were not changed after seeing these results. Twenty synthetic cases and one trial are a demo, not a model ranking or a production estimate.

## Tests and coverage

`tools/tests/test_claims_review.py`: 59 offline tests (dataset coverage, label derivation, deterministic and seeded runs, gate meta-eval, wording probes for hedges, verdicts and authority claims, text that contradicts the record, abstention that does not name what is missing, read-only base URLs and full-match allowlist, seed-note stripping, prompt and judge leakage, kappa math, live-lane opt-in and provider errors, the Anthropic adapter's request shape with a stand-in SDK module). Coverage of the new package: `gate.py`, `models.py`, `prompt.py` 100%, `runner.py` 94%, `reviewers.py` 91%; `packet.py` 51% and `capture.py` 24% because their network paths run against the sandbox in the CI drift check, not under pytest.

## Advisory judge

`tools/claims_review/judge.py` grades clarity and grounded reasoning with a short rubric (good, bad and abstain examples). It is **advisory**: the gate decides pass/fail. The judge sees the packet's reviewer view and the explanation, never the human or deterministic label (tested). Agreement is reported as exact match and Cohen's kappa, separately for the calibration and held-out splits, with the disagreements listed.

The human labels in `judge-calibration.v1.jsonl` were proposed by the session that built this feature and are pending the repository owner's review. Two items (J07, J13) are correct but unclear: they pass the gate and are labeled bad. That is the gap the judge is for.

## Commands

```bash
pip install -e "./tools[dev]"

# offline, no model, no key
python -m tools.cli review-eval --reviewer deterministic             # exit 0
python -m tools.cli review-eval --reviewer replay \
  --replay evals/claims-review/v1/seeded-bad-explanations.v1.jsonl   # exit 1, by design
python -m tools.cli review-gate-check                                # exit 0 if the gate agrees on every candidate

# needs the local sandbox (npm start in server/); reads only
python -m tools.cli review CLM-00101 --base-url http://localhost:3000
python -m tools.cli review-capture --check --base-url http://localhost:3000

# opt-in live lane: billed by your provider, bounded by --max-calls and --max-tokens
pip install -e "./tools[anthropic]"            # or [openai]
LLM_ENABLED=true LLM_PROVIDER=anthropic python -m tools.cli review-eval --reviewer live --max-calls 20
LLM_ENABLED=true LLM_PROVIDER=anthropic python -m tools.cli review-judge --max-calls 14
```

Scorecards are written to `reports/claims-review/` (JSON and Markdown): dataset and snippet-catalog hashes, reviewer and provenance, lanes run and not run, the primary metric with its interval, results by class, failing dimensions, and every case. For a live run they also record provider, model, prompt version, latency and token counts.

Live adapter notes (`tools/agents/_common/llm_anthropic.py`, `llm_openai.py`): the Anthropic adapter defaults to `claude-opus-5-5` (override with `ANTHROPIC_MODEL`), sets `effort` (default `medium`, `ANTHROPIC_EFFORT`), constrains output with the JSON schema, and enables server-side refusal fallbacks (`fallbacks="default"`, beta `server-side-fallback-2026-07-01`). A refusal is recorded as a failed case, never retried. The OpenAI adapter uses temperature 0 and JSON mode; the gate enforces the schema.
