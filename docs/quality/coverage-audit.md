# Coverage and integrity audit

| | |
|---|---|
| Baseline commit | `ef478178658d` (`origin/main`; the static audit was on 2026-12-20, this run on 2026-12-21) |
| Audit branch | `feature/ai-claims-review-eval` |
| Environment | Windows 11, Node 24.13, JBR 17, Maven 3.9.9 via `mvnw`, Python 3.14. Server on port 3100. Local runs only; no remote CI run yet |
| Artifacts | `docs/quality/artifacts/baseline/`, `docs/quality/artifacts/after/` |

This file covers Task 1 only: how much of the existing behavior the suite really checks, and the repairs. The new AI review path is documented separately in `docs/ai-claims-review-eval.md`.

## 1. Inventory at baseline

| Suite | Discovered | Executed | Passed | Failed | Skipped | Blocked |
|---|---|---|---|---|---|---|
| Karate API (`ClaimsKarateRunner`, default tags) | 28 test scenarios in 15 test features, plus 3 `_common` helper features | 26 scenarios in 14 features | 26 | 0 | 4 features: 3 `@ignore` helpers and `_demo` (excluded by `~@intentional-failure`) | 0 |
| Karate demo-failure profile (`--tags @demo-failure`) | 2 | 2 | 0 | 2 (intended: `match failed: EQUALS`) | 0 | 0 |
| pytest (`tools/tests`) | 14 | 14 | 14 | 0 | 0 | 0 |
| Node unit tests (server) | none existed | | | | | |

Surefire reports one JUnit test for the whole Karate run, so the scenario counts above come from `karate-summary-json.txt` (`docs/quality/artifacts/baseline/karate-run-summary.json`), not from Surefire.

## 2. Integrity findings

No empty specs, assertion-free scenarios or retries were found: every Karate scenario asserts status and values. The gaps are in *what* is asserted.

| # | Finding | Evidence |
|---|---|---|
| F1 | Each of the nine rules had one positive scenario. Frequency, invalid provider and phantom billing had no legitimate near miss, and no threshold was tested on both sides (frequency day 7 vs day 8, duplicate-service day 30 vs 31, MUE limit + 1). | Baseline mutation run: 9 of 12 seeded off-by-one and priority regressions survived the whole Karate suite (table in section 4). |
| F2 | The priority model (`DENY > ADJUST > MANUAL_REVIEW > APPROVE`) and the documented co-firing table were never exercised through the API. | `rulesEngine.js` `compareScore` (lines 85-90) had zero hits in the API-lane coverage run. |
| F3 | No scenario checked that claim status, adjudication, 835 amounts, alert records, `adjudication.alerts` and the event log agree with each other. | Seeded regression M12 (denied claim still bills the patient) survived. |
| F4 | `docs/business-rules.md` said the phantom-billing mismatch path "only fires after store mutations". It is reachable through the API: the validator only checks that the encounter exists. | New scenario submits `MBR-00010` with `ENC-00001` (an `MBR-00001` encounter): accepted at create time, denied at submit. Doc corrected. |
| F5 | `FRAUD_DUPLICATE_CLAIM` checks a 90-day window *after* requiring the same date of service, so the window can never exclude a match. | `server/rules/fraud-duplicate-claim.js` lines 51-52. Documented, rule semantics unchanged. |
| F6 | In `pickWinningAction`, severity and category tie-breakers cannot change the outcome, because only the action is returned. | Unit test `engine.priority.test.js`: action outranks severity; severity never changes the returned action. |
| F7 | `_common/helpers.feature` was never called, and its scenarios had no tags, so `call read('...@createClaim')` could not select one. | Tags added; the new boundary feature calls them. |
| F8 | `INTERNAL_RULE_ERROR` isolation is unreachable through the API (no rule throws on valid input). | Covered at unit level by injecting a throwing rule. |
| F9 | `daysBetween` uses an absolute difference, so a claim dated *after* the one being adjudicated also counts as history. | Noted for the owner; behavior unchanged and documented here. |
| F10 | `tools/agents/_common/llm.py` `chat()` was a `NotImplementedError` stub. | Implemented for the review eval (Task 2), opt-in only. |
| F11 | No tier-2 procedure exists in `server/data/codes.json`, so the tier thresholds of `ABUSE_UPCODING` (tier >= 2) and `WASTE_UNNECESSARY_PATTERN` (tier >= 3) cannot be tested through the API at their exact edge. | Mutants M06 and M07 survive the Karate lane by construction; the unit lane injects tier-2 codes and kills both. |

## 3. Coverage matrix (critical behavior)

API = Karate through the running server. Unit = `server/test/*.test.js` against the rule modules.

| Behavior | Baseline | After |
|---|---|---|
| Positive trigger, all 9 rules | API (1 each) | API (unchanged) |
| Legitimate near miss | API for 6 rules | API for 8 rules (+ frequency day 8, duplicate rebill one cent higher, DRAFT sibling); unit for all 9 |
| Exact threshold, both sides | none | API: MUE limit + 1, frequency at limit and inclusive day 7, duplicate service day 30/31. Unit: every threshold, incl. tier 2 |
| Phantom mismatch branch | none | API (member and date mismatch, flags asserted) |
| Rule co-firing and priority | none | API: 4 documented co-firing cases. Unit: priority order, severity cannot outrank action, unknown action, throwing rule isolated |
| Cross-record consistency | partial (events feature) | API: every boundary and overlap scenario runs `_common/consistency.feature` (status history, 835 identities in cents, alert IDs, event TRN, `CLAIM_ADJUDICATED` metadata) |
| Payment math per action | API spot values | Unit: cent-exact identities for every action from $0.01 to $500, multi-line rounding |
| Intentional failure demo | 2 failing scenarios | unchanged, still excluded by default and still fails when selected |

## 4. Measured results

### Seeded regressions (mutation smoke)

`server/scripts/mutation-smoke.js` applies one hand-written regression at a time to the real source, runs a lane, and restores the file: in a `finally` block, on SIGINT/SIGTERM, and at the next start from `target/mutation-smoke/pending-restore.json` if the process was killed outright. The Karate lane refuses to start if its port already serves `/health` (another server would answer from unmutated code), waits for the forked server to exit between mutants, saves each mutant's Karate summary under `target/mutation-smoke/karate/`, and puts the clean run's reports back in `target/karate-reports` at the end. Each mutant is a plausible bug, not a random edit.

| ID | Regression | Karate baseline | Karate after | Unit lane (new) |
|---|---|---|---|---|
| M01 | MUE limit becomes exclusive | caught | caught | caught |
| M02 | frequency window loses its inclusive last day | **survived** | caught | caught |
| M03 | frequency limit off by one | caught | caught | caught |
| M04 | duplicate-service window loses day 30 | **survived** | caught | caught |
| M05 | duplicate check ignores billed amount | **survived** | caught | caught |
| M06 | tier-2 E/M upcoding no longer flagged | **survived** | survived (F11) | caught |
| M07 | tier-2 imaging flagged as unnecessary | **survived** | survived (F11) | caught |
| M08 | phantom billing ignores encounter date | **survived** | caught | caught |
| M09 | DRAFT claims count as billing history | **survived** | caught | caught |
| M10 | MANUAL_REVIEW outranks ADJUST | **survived** | caught | caught |
| M11 | ADJUST reduction 40% instead of 50% | caught | caught | caught |
| M12 | denied claim still bills the patient | **survived** | caught | caught |
| | **Total** | **3/12** | **10/12** | **12/12** |

Files: `artifacts/baseline/mutation-karate.json`, `artifacts/after/mutation-karate.json`, `artifacts/after/mutation-unit.json`. `--expect-survivors M06,M07` makes the Karate lane exit 0 only if exactly those two survive; CI's manual Karate mutation step uses it, so a drop below 10/12 fails the job.

Correction, found in review: the first saved `artifacts/after/karate-run-summary.json` was the Karate report of the last mutant run (M12 applied: 36 passed, 3 failed), because every mutant run overwrote `target/karate-reports`. It was replaced with a clean run (39/39), and the harness now restores the clean reports.

### Suite counts

| Suite | Baseline | After |
|---|---|---|
| Karate default run | 26/26 passed, 14 features | 39/39 passed, 16 features (+4 overlap, +9 boundary) |
| Karate demo-failure profile | 2 failed as designed | 2 failed as designed |
| Node unit tests | none | 55/55 passed, 9 suites |
| pytest | 14/14 | 73/73 (59 added with the review eval, `docs/ai-claims-review-eval.md`) |

### Line and branch coverage (V8 via c8, real instrumentation)

API lane = the server process under the full default Karate run, all server files in the denominator (`--all`).

| Scope | Baseline lines | After lines | Baseline branches | After branches |
|---|---|---|---|---|
| All server files | 86.10% (1773/2059) | 87.37% (1799/2059) | 71.62% (255/356) | 73.02% (268/367) |
| `rules/rulesEngine.js` | 80.20% | 85.41% | 62.5% (10/16) | 71.42% (15/21) |
| `rules/fraud-phantom-billing.js` | 67.85% | 91.66% | 77.77% (7/9) | 90% (9/10) |

Unit lane (new, `npm run coverage:unit`): `server/rules` 99.87% lines, 85.41% branches; `adjudicator.js` 100% lines, 91.66% branches.

How to read these numbers:

* V8 counts comment lines, so line % is inflated for heavily commented files. Rule files showed 100% lines at baseline while 9 of 12 seeded regressions survived; the mutation table is the better measure here.
* V8 discovers branches as code runs, so the branch denominator grows (356 to 367) when new paths execute. Branch % before and after are close but not strictly comparable.
* Python tooling (pytest-cov, branch mode, `tools/tests` omitted): baseline 22.5% of 742 statements (`artifacts/baseline/tools-coverage.json`). After Task 2: 56.2% of 1558 statements (`artifacts/after/tools-coverage.json`); the older modules are unchanged and the growth is the new review package.

## 5. Repairs and regression proof

| Gap | Repair | Proof |
|---|---|---|
| F1 thresholds | `features/boundaries/rule_boundaries.feature` (9 scenarios); `server/test/rules.boundaries.test.js` | M02, M04, M05, M09 now caught by Karate; all thresholds caught by unit lane |
| F2 priority | `features/overlap/rule_overlaps.feature` (4 scenarios, the documented co-firing table); `server/test/engine.priority.test.js` | M10 caught; `compareScore` executed |
| F3 consistency | `features/_common/consistency.feature`, called by every new scenario | M12 caught |
| F4 phantom doc | Scenario plus doc correction | M08 caught |
| F7 dead helpers | Tags on `_common/helpers.feature` | used by the boundary feature |
| F8 rule errors | `engine.priority.test.js` injects a throwing rule | outcome stays ADJUST, SYSTEM alert recorded |
| Payment math | `server/test/adjudicator.amounts.test.js` | M11, M12 caught by unit lane |

No rule semantics were changed. F5, F6 and F9 are documented for the owner instead of "fixed", because changing them changes adjudication outcomes.

## 6. Commands

```bash
# server for the API lane (any free port)
cd server && npm ci && PORT=3100 npm start
# Karate default run (serial; the suite resets shared state)
BASE_URL=http://localhost:3100 ./mvnw -B test
# intentional failure demo (expected to fail)
BASE_URL=http://localhost:3100 ./mvnw -B test -Dkarate.options="--tags @demo-failure"
# Node unit tests and coverage (Node 20.19+ or 22.12+)
cd server && npm test && npm run coverage:unit
# API-lane coverage: starts its own server, runs Karate, writes target/coverage/server-api-lane
cd server && COVERAGE_PORT=3100 npm run coverage:api
# seeded regressions (exit 0 only if every mutant is caught)
cd server && npm run mutation:smoke -- --lane unit
cd server && MUTATION_PORT=3100 npm run mutation:smoke -- --lane karate --expect-survivors M06,M07
```
