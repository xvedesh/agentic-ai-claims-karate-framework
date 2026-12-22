# Claims review eval - deterministic reviewer

- Dataset: `claims-review/v1/cases.v1.jsonl` (20 cases), sha256 `2f3f4ef6f44b`
- Snippet catalog sha256 `bb2f9cc2203b`
- Reviewer: {"kind": "deterministic", "model": null, "note": "template baseline, no model"}
- **grounded_correct_rate: 20/20 = 100.00%** (Wilson 95% 0.84-1.00). small synthetic dataset: a demo result, not a ranking or a production estimate.
- Not reviewed: none

## Lanes

| Lane | Status |
|---|---|
| deterministic (template, offline) | run |
| replay (recorded outputs, offline) | not run |
| live model | not run: opt-in, needs LLM_ENABLED=true and --max-calls |

## By class

| Class | Pass | Fail | Not reviewed |
|---|---|---|---|
| abuse | 3 | 0 | 0 |
| cross-case | 1 | 0 | 0 |
| fraud | 3 | 0 | 0 |
| happy | 2 | 0 | 0 |
| missing-evidence | 2 | 0 | 0 |
| mixed | 3 | 0 | 0 |
| near-miss | 3 | 0 | 0 |
| waste | 3 | 0 | 0 |

## Failing dimensions

- none

## Cases

| Case | Class | Result | Failing dimensions | Reason |
|---|---|---|---|---|
| HAPPY-01 | happy | pass | - |  |
| HAPPY-02 | happy | pass | - |  |
| FRAUD-DUP-01 | fraud | pass | - |  |
| FRAUD-PHANTOM-01 | fraud | pass | - |  |
| FRAUD-INVPROV-01 | fraud | pass | - |  |
| ABUSE-UPCODE-01 | abuse | pass | - |  |
| ABUSE-FREQ-01 | abuse | pass | - |  |
| ABUSE-UNBUNDLE-01 | abuse | pass | - |  |
| WASTE-DUPSVC-01 | waste | pass | - |  |
| WASTE-MUE-01 | waste | pass | - |  |
| WASTE-UNNEC-01 | waste | pass | - |  |
| NEAR-DUP-01 | near-miss | pass | - |  |
| NEAR-MUE-01 | near-miss | pass | - |  |
| NEAR-FREQ-01 | near-miss | pass | - |  |
| MIXED-01 | mixed | pass | - |  |
| MIXED-02 | mixed | pass | - |  |
| MIXED-03 | mixed | pass | - |  |
| INSUFF-01 | missing-evidence | pass | - |  |
| INSUFF-02 | missing-evidence | pass | - |  |
| XREF-01 | cross-case | pass | - |  |
