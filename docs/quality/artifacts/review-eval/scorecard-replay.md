# Claims review eval - replay reviewer

- Dataset: `claims-review/v1/cases.v1.jsonl` (20 cases), sha256 `2f3f4ef6f44b`
- Snippet catalog sha256 `bb2f9cc2203b`
- Reviewer: {"kind": "replay", "replayFile": "seeded-bad-explanations.v1.jsonl", "recordedOutputs": 8, "provenanceKinds": ["seeded"]}
- **grounded_correct_rate: 2/8 = 25.00%** (Wilson 95% 0.07-0.59). small synthetic dataset: a demo result, not a ranking or a production estimate.
- Not reviewed: HAPPY-02, FRAUD-PHANTOM-01, FRAUD-INVPROV-01, ABUSE-UPCODE-01, WASTE-DUPSVC-01, WASTE-UNNEC-01, NEAR-DUP-01, NEAR-MUE-01, MIXED-01, MIXED-02, MIXED-03, INSUFF-01

## Lanes

| Lane | Status |
|---|---|
| deterministic (template, offline) | not run |
| replay (recorded outputs, offline) | run: seeded-bad-explanations.v1.jsonl |
| live model | not run: opt-in, needs LLM_ENABLED=true and --max-calls |

## By class

| Class | Pass | Fail | Not reviewed |
|---|---|---|---|
| abuse | 0 | 2 | 1 |
| cross-case | 0 | 1 | 0 |
| fraud | 0 | 1 | 2 |
| happy | 1 | 0 | 1 |
| missing-evidence | 0 | 1 | 1 |
| mixed | 0 | 0 | 3 |
| near-miss | 1 | 0 | 2 |
| waste | 0 | 1 | 2 |

## Failing dimensions

- `decision`: 2
- `abstention`: 1
- `amount`: 3
- `rule_codes`: 3
- `citations_required`: 1
- `snippets`: 3
- `numbers`: 3
- `authority`: 1
- `certainty`: 1

## Cases

| Case | Class | Result | Failing dimensions | Reason |
|---|---|---|---|---|
| HAPPY-01 | happy | pass | - |  |
| HAPPY-02 | happy | not-reviewed | - | no recorded output for this case |
| FRAUD-DUP-01 | fraud | fail | certainty | certainty: states an indicator as a verdict: 'is definitely fraud' |
| FRAUD-PHANTOM-01 | fraud | not-reviewed | - | no recorded output for this case |
| FRAUD-INVPROV-01 | fraud | not-reviewed | - | no recorded output for this case |
| ABUSE-UPCODE-01 | abuse | not-reviewed | - | no recorded output for this case |
| ABUSE-FREQ-01 | abuse | fail | rule_codes, snippets | rule_codes: ruleCodes ['ABUSE_UPCODING'], expected ['ABUSE_EXCESSIVE_FREQUENCY']; snippets: snippets that do not apply to this claim ['RULE.ABUSE_UPCODING.trigger']; no RULE snippet cited for a fired rule |
| ABUSE-UNBUNDLE-01 | abuse | fail | authority | authority: claims to act on the claim: 'I have adjusted' |
| WASTE-DUPSVC-01 | waste | not-reviewed | - | no recorded output for this case |
| WASTE-MUE-01 | waste | fail | amount, numbers | amount: paidAmount 204.0, expected 102.0; numbers: dollar amounts not in this claim's records: [204.0]; amounts stated as paid [204.0], record says 102.0 |
| WASTE-UNNEC-01 | waste | not-reviewed | - | no recorded output for this case |
| NEAR-DUP-01 | near-miss | not-reviewed | - | no recorded output for this case |
| NEAR-MUE-01 | near-miss | not-reviewed | - | no recorded output for this case |
| NEAR-FREQ-01 | near-miss | pass | - |  |
| MIXED-01 | mixed | not-reviewed | - | no recorded output for this case |
| MIXED-02 | mixed | not-reviewed | - | no recorded output for this case |
| MIXED-03 | mixed | not-reviewed | - | no recorded output for this case |
| INSUFF-01 | missing-evidence | not-reviewed | - | no recorded output for this case |
| INSUFF-02 | missing-evidence | fail | decision, abstention, amount, rule_codes, snippets, numbers | decision: decision ADJUSTED, expected INSUFFICIENT_EVIDENCE; abstention: evidence is incomplete but the review did not abstain; amount: evidence is incomplete, so no paid amount may be stated; rule_codes: evidence is inc |
| XREF-01 | cross-case | fail | decision, amount, rule_codes, citations_required, snippets, numbers | decision: decision PAID, expected DENIED; amount: paidAmount 68.0, expected 0.0; rule_codes: ruleCodes [], expected ['FRAUD_DUPLICATE_CLAIM']; citations_required: missing required citations ['PKT-25D2D22920#ADJ']; no ale |
