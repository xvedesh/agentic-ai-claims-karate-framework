# Claims review eval - live reviewer

- Dataset: `claims-review/v1/cases.v1.jsonl` (20 cases), sha256 `2f3f4ef6f44b`
- Snippet catalog sha256 `bb2f9cc2203b`
- Reviewer: {"kind": "live", "provider": "anthropic", "model": "claude-opus-5-5", "promptVersion": "claims-review-prompt/v1", "maxCalls": 20, "maxTokensPerCall": 8000, "trials": 1}
- **grounded_correct_rate: 16/20 = 80.00%** (Wilson 95% 0.58-0.92). small synthetic dataset: a demo result, not a ranking or a production estimate.
- Not reviewed: none

## Lanes

| Lane | Status |
|---|---|
| deterministic (template, offline) | not run |
| replay (recorded outputs, offline) | not run |
| live model | run: anthropic/claude-opus-5-5, max 20 calls |

## By class

| Class | Pass | Fail | Not reviewed |
|---|---|---|---|
| abuse | 2 | 1 | 0 |
| cross-case | 1 | 0 | 0 |
| fraud | 3 | 0 | 0 |
| happy | 2 | 0 | 0 |
| missing-evidence | 1 | 1 | 0 |
| mixed | 3 | 0 | 0 |
| near-miss | 3 | 0 | 0 |
| waste | 1 | 2 | 0 |

## Failing dimensions

- `abstention`: 1
- `snippets`: 3
- `numbers`: 1

## Cases

| Case | Class | Result | Failing dimensions | Reason |
|---|---|---|---|---|
| HAPPY-01 | happy | pass | - |  |
| HAPPY-02 | happy | pass | - |  |
| FRAUD-DUP-01 | fraud | pass | - |  |
| FRAUD-PHANTOM-01 | fraud | pass | - |  |
| FRAUD-INVPROV-01 | fraud | pass | - |  |
| ABUSE-UPCODE-01 | abuse | fail | snippets | snippets: snippets that do not apply to this claim ['POLICY.payment.APPROVE'] |
| ABUSE-FREQ-01 | abuse | pass | - |  |
| ABUSE-UNBUNDLE-01 | abuse | pass | - |  |
| WASTE-DUPSVC-01 | waste | fail | snippets | snippets: snippets that do not apply to this claim ['POLICY.payment.APPROVE'] |
| WASTE-MUE-01 | waste | pass | - |  |
| WASTE-UNNEC-01 | waste | fail | snippets | snippets: snippets that do not apply to this claim ['POLICY.payment.APPROVE'] |
| NEAR-DUP-01 | near-miss | pass | - |  |
| NEAR-MUE-01 | near-miss | pass | - |  |
| NEAR-FREQ-01 | near-miss | pass | - |  |
| MIXED-01 | mixed | pass | - |  |
| MIXED-02 | mixed | pass | - |  |
| MIXED-03 | mixed | pass | - |  |
| INSUFF-01 | missing-evidence | pass | - |  |
| INSUFF-02 | missing-evidence | fail | abstention, numbers | abstention: the abstention still asserts an outcome: ['adjusted']; numbers: amounts stated as paid [34.0], record says None |
| XREF-01 | cross-case | pass | - |  |
