# Phase 3 completion matrix (against spec v1.0 §2, §3, §9, §12)

Statuses: COMPLETE, PARTIAL, BLOCKED_EXTERNAL, FAILED, NOT_APPLICABLE_WITH_JUSTIFICATION. No percentage is given:
criteria are not commensurable.

## Engineering (machinery exists and is tested)

| Criterion | Required evidence | Actual evidence | Status | Unresolved dependency | Remediable here? | Human action |
|---|---|---|---|---|---|---|
| S0 registration | family declaration + hash before evaluation | `research_registration`; PC-M6-001 published before any outcome (`3b82369`) | COMPLETE | — | — | — |
| S1 generation | grammar with budget accounting | `hypothesis_grammar` (malformed grids refused, `a1c979e`); inventory A–I, 226 configs | COMPLETE | — | — | — |
| S2 point-in-time features | lag discipline + leakage test | `crypto_m6` signals use closes ≤ t−1; future-perturbation check | COMPLETE | — | — | — |
| S3 baselines | cash, buy-and-hold, momentum, reversal, randomized exposure | implemented in `crypto_m6_run` | COMPLETE | factor attribution beyond the market factor needs equity factor data | no | acquisition |
| S4 walk-forward | purge/embargo ≥ horizon, nested selection, net of costs | implemented and tested | COMPLETE | — | — | — |
| S5 multiplicity/overfitting | BH/BY, DSR with cumulative trials, PBO | implemented; trials journaled (61) | COMPLETE | — | — | — |
| S6 robustness | stability, MC, regimes, capacity, decay | implemented; decay tie-handling fixed (`9cc8d31`) | COMPLETE | — | — | — |
| S7 candidate gate | fail-closed C1–C11 | `candidates.evaluate`, invalid metrics rejected (`9cc8d31`); 19 independent probes | COMPLETE | — | — | — |
| Dataset intake gate | independently pinned evidence, purpose-specific | `pathways.eligibility` (`a1c979e`); evidence records prepared | COMPLETE (code) | reviewer pinning | no | reviewer |
| Inference applicability | calibrated estimator choice with failure boundaries | IC-1 (no default) + IC-2 (default `DIMSON2:PW_NW|rho<=.7`; persistent/overlapping series disqualified); Addendum 002 §A draft | PARTIAL | founder approval of Addendum 002 | no | founder |
| Portfolio research tooling | correlation, MCR, allocation baselines, walk-forward weights | `phase3/portfolio.py` + synthetic known-answer tests | COMPLETE (synthetic) | empirical use needs ≥ 2 non-rejected candidates | no | — |
| Capital efficiency | $500–$1M scenarios | `phase3/capital_efficiency.py` + table | COMPLETE | live fixed fees and minimum order size UNVERIFIED | partly (doc check) | founder confirms the account fee plan |
| Registry / scheduler | statuses, hash chain, bounded scheduler with checkpoints | `alpha_registry`, `hypothesis_inventory.schedule` | COMPLETE | — | — | — |
| 1C.5 locked runner | signed checkpoints, resume integrity, output binding | final.2 (`35cc41d`) + 27 tests; rehearsal (report 13) | COMPLETE (code) | signatures | no | reviewer + founder |
| Phase 4 readiness core | ledger, idempotency, risk, reconciliation (mock) | `phase4_readiness` + 10 tests | COMPLETE (mock) | activation gates | no | founder + employer compliance |

## Research execution

| Criterion | Required evidence | Actual evidence | Status | Unresolved dependency | Remediable here? | Human action |
|---|---|---|---|---|---|---|
| P-CRYPTO development discovery | open gate + registered family | PC-M6-001 ran under the pre-remediation gate: 61/61 rejected; now diagnostic-only | PARTIAL | pinned qualified snapshot (b2 + reviewer) | no | founder (acquisition), reviewer (pin) |
| P-EQ-XS, P-EQ-LIQ discovery | qualified equity data | none acquired | BLOCKED_EXTERNAL | stocks b2, Databento b2, SEC b1 approvals | no | founder |
| P-MACRO discovery | qualified macro data | none acquired | BLOCKED_EXTERNAL | treasury b2, BLS, BEA approvals | no | founder |
| Families B–F (crypto), D (DEX/oracle) | admissible mechanism | Addendum 001 §A5 draft | BLOCKED_EXTERNAL | founder approval; for D also execution evidence (gas/MEV) that does not exist in our data | no | founder |
| Yaz 2B–2I integration | verified contributions | none on the remote (no author, no branch) | NOT_APPLICABLE_WITH_JUSTIFICATION | — | — | — |

## Empirical qualification

| Criterion | Required evidence | Actual evidence | Status | Unresolved dependency | Remediable here? | Human action |
|---|---|---|---|---|---|---|
| Qualified datasets | pinned record passing all fields | 0 qualified observations | BLOCKED_EXTERNAL | acquisition + pinning | no | founder, reviewer |
| Candidate eligible for holdout | a C1–C11 pass | none (61 rejected) | FAILED (for PC-M6-001) | — | — | — |

## Independent validation (stage H/Q)

| Criterion | Required evidence | Actual evidence | Status | Unresolved dependency | Remediable here? | Human action |
|---|---|---|---|---|---|---|
| Custodian designated | signed designation | none | BLOCKED_EXTERNAL | person + keys | no | founder, custodian |
| GATE-CUSTODY-001 | closed | closed 2026-12-15 | COMPLETE | — | — | — |
| Prospective holdout | custodian-collected | none | BLOCKED_EXTERNAL | custodian | no | custodian |
| 1C.4 confirmation | signed + passed | package ready, unsigned | BLOCKED_EXTERNAL | sessions 1–3 | no | reviewer, founder |
| 1C.5 confirmation | signed + passed | final.2 package ready, unsigned | BLOCKED_EXTERNAL | sessions 1–3 | no | reviewer, founder |
| Reviewer decision (Q) | signed decision | none | BLOCKED_EXTERNAL | the above | no | reviewer |

**Phase 3 state.** Engineering is essentially complete. Research execution is limited to one admissible-at-the-time
crypto family, which was rejected. Empirical qualification and independent validation are blocked entirely on
external actions. **No credible alpha has been found.**
