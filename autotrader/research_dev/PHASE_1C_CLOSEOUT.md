# Phase 1C closeout record — 2026-12-14

**Phase 1C is NOT closed.** No claim family is qualified. Qualification needs a locked
confirmation run with an independent seed and an independent reviewer's decision. For every
family, at least one of these is missing. Claude implemented and evaluated everything below and
cannot qualify its own work.

## Claim-family dispositions

| Claim family | Development | Confirmation | Independent review | Disposition |
|---|---|---|---|---|
| D2 mean inference | supported (1C.4 dev; 72.2M-trial core + stress rehearsed) | protocol locked-ready, **not run**: authorization signatures absent | none | **unresolved: pending signatures, confirmation, qualification** |
| D2 Sharpe inference | supported (1C.4 dev) | as above, **not run** | none | **unresolved: pending signatures, confirmation, qualification** |
| A factor-adjusted alpha | EWC_T supported; 4 baselines failed | proposed (C5-A), not implemented | none | development-supported, not qualified |
| B1 D2 extreme tails | supported at ≥ 2.5e-4; fails at 5e-5 (ARMA−) | proposed (C5-B1) | none | development-supported for K·α-levels ≥ 2.5e-4, not qualified |
| B2 FDR (BH under PRDS, BY) | supported, K ≤ 1000 | proposed (C5-B2) | none | development-supported, not qualified |
| B2 FWER (Bonferroni, Holm on D2) | failed registered rule, marginally | not proposed | none | exploratory |
| B2 dependence-preserving max-t (MAXT_MBB) | **failed** (FWER to .082) | not proposed | none | failed; frozen Romano–Wolf remains failed (1C.4) |
| C adaptive selection: single-use holdout | supported | proposed (C5-C) | none | development-supported, not qualified |
| C naive and holdout-reuse selection | failure demonstrated | n/a | n/a | prohibited by governance |
| C GA / ML search | not simulated | n/a | none | unresolved; only via registered holdout |
| D real-data eligibility screen | failed calibration criterion (3/68 cells) | not proposed | none | exploratory refusal gate |
| E governance (registry, `request_validation`) | implemented, tested, fail-closed | n/a (software control) | none | in force; labels all accepted requests `exploratory` |

## What remains

1. **Human signatures, which Claude cannot provide.** The full list is in
   `phase1c5/CONFIRMATION_AUTHORIZATION_PACKAGE.md §4`:
   - reviewer and owner keys;
   - Phase 1C.4 approval and seed commitment, reveal, and budget;
   - Phase 1C.5 approvals once its runner exists.
2. **Phase 1C.4 confirmation run.** About 2,500 CPU-s on the local machine, after round 2.
3. **Phase 1C.5 locked runner.** Implementation by Claude, then rounds 3 and 4.
4. **Reviewer qualification decisions** for each family.

## Boundaries kept

- No market data accessed in Phase 1C.5.
- Pre-2024 development boundary enforced in `request_validation`.
- No protected observations, paper orders, live orders or money spent.
- `main` untouched.
