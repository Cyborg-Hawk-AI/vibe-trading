# Phase 1C.5 development pre-registration

**Version** `1C.5-dev.1`. Machine-readable twin: `prereg.py` (its `digest()` is recorded in
results). Committed and pushed **before** any Phase 1C.5 outcome was computed.

**Seeds.** `DEV_SEED` is derived from a public rule (development seed; not independent).
**Compute.** Fail-closed local ledger of 5,400 CPU-s (no new jobs above 4,860), USD 0. This is
separate from the signed Phase 1C.4 confirmation budget, which is not used. **Data.** Synthetic
only; no market data, protected periods or orders.

Nothing here can become qualified without:
- a locked confirmation protocol;
- an independently supplied seed;
- an independent reviewer's decision.

Development results classify each candidate as failed, exploratory or development-supported only.

## A. Factor-adjusted alpha

**Model and estimator.**
- Model: y_t − rf_t = α + β′F_t + ε_t, with tradable factor excess returns over the same period as
  y. Costs are already deducted from y.
- Estimator: OLS on X_t = (1, F_t′).
- Influence of α̂: IF_t = [Q⁻¹X_t e_t]₀ with Q = X′X/n. This carries the uncertainty of the
  estimated loadings, since α̂ = ȳ − β̂′F̄, so IF_t = e_t(1 − F̄′S_FF⁻¹(F_t − F̄)) to first order.
- se = √(LRV(IF)/n).

**Candidates.**
- OLS-iid and HC0-normal are classical baselines. They ignore serial dependence.
- NW-normal is the 1C.4 reference.
- NW fixed-b.
- **EWC-t (primary)**: D2 applied to IF_t.

**Matrix.**
- Residuals iid, AR(.3), MA(−.55), GARCH.
- Designs: base, and collinear (corr(F2, F3) = .9).
- n = 252, 1000; N = 10,000 per cell.
- Costs are volatility-linked turnover; net α = 0 is planted, with power at α = .10 and
  .15 residual-sd.

**Stress (non-gating).**
- Omitted priced factor: α̂ is then a pseudo-true intercept, not α.
- β break at n/2.
- t3 residuals.

**Refusals** (deterministic tests): missing or non-finite observations, misaligned timestamps,
rank-deficient or ill-conditioned design, n < 10(K + 1).

**Real-model eligibility** is separate. Any real factor model needs a registered identity,
construction, vintage, publication lag, cost convention and `availability_verified = true`.

## B. Multiple testing

**B1 Extreme-tail calibration of D2 p-values.** Bonferroni and Holm at K hypotheses use marginal
tails at α/K. Matrix:
- 10 in-scope DGPs at n = 252 (the smallest ν, 15);
- mean and Sharpe;
- 10⁶ null trials per cell;
- levels .005, .001, 2.5e-4, 5e-5 (K = 10, 50, 200, 1000).

**B2 Families.** x_{t,k} = √ρ·c_t + √(1−ρ)·u_{t,k} + δ·1{k alternative}, with c and u
independent unit-variance AR(.3).
- K ∈ {10, 50, 200, 1000}; ρ ∈ {0, .5, .9}; alternatives π1 ∈ {0, .2} with δ = .30.
- n = 252 (all K); n = 1000 (K = 10, 200).
- Procedures: Bonferroni, Holm, BH and BY on D2 p-values, and **MAXT_MBB**.

**MAXT_MBB derivation.**
- Moving blocks of length b = ⌈n^(1/3)⌉ are resampled **with the same block starts for every
  strategy**, which preserves cross-sectional and serial dependence.
- With m = ⌊n/b⌋ blocks, the data statistic is t_k = √(mb)·x̄_k/σ̂_k, where σ̂_k² = b × the
  sample variance of the m non-overlapping block means.
- In the bootstrap world the resampled blocks are i.i.d. draws of overlapping block means. The
  identical functional σ̂*_k² = b × the sample variance of the m selected block means is unbiased
  up to (m − 1)/m for the bootstrap variance of √(mb)·x̄*_k. So the bootstrap pivot
  t*_k = √(mb)(x̄*_k − E*x̄*_k)/σ̂*_k is studentized by the **matched** estimator. This removes
  the mismatch that broke 1C.3 and the frozen Romano–Wolf procedure, which divides resamples by
  the data's se.
- Romano–Wolf step-down with B = 499.
- The frozen Romano–Wolf procedure is not re-run. Its failure (FWER .07–.13) is in the 1C.4 E4
  evidence.

**Theory for the FDR candidates.** BH controls FDR under PRDS. One-sided Gaussian-limit tests
with nonnegative equicorrelation satisfy PRDS. BY controls FDR under arbitrary dependence.

## C. Adaptive selection

**Protocols.**
- NAIVE: select and test on the same data.
- **HOLDOUT**: select on train (504), embargo 10, one D2 test on an untouched 252-observation
  holdout.
- HOLDOUT_REUSE5: the holdout is consulted to choose among five.
- MAXT_FULL: a selection-adjusted max-t over every evaluated candidate.

**Why HOLDOUT is valid.** The selected index is a function of the training data alone. Under
short memory, the holdout block after an embargo is close to independent of training. So one D2
test of the selected strategy has size α + O(mixing at the embargo lag), whatever the search
(GA, ML, hyperparameters, LLM proposals) was. Requirements:
- every evaluated candidate is recorded, via `multiplicity.family_declaration` and the journal's
  `search_history`, which never resets;
- the holdout is opened **once**;
- overlapping labels need an embargo of at least the label horizon.

**Matrix.**
- K ∈ {50, 200, 1000}; ρ ∈ {0, .5}.
- Returns AR(.3), or 5-period overlapping sums (MA(4)).
- Complete null, and one planted strategy with δ = .30.
- N = 2000.

DSR and PBO stay diagnostics.

## D. Real-data eligibility screen (fail-closed)

Steps, in order:
1. Grid, completeness and finiteness checks; no imputation.
2. Supported n.
3. Persistence: refuse if lag-1 autocorrelation of the influence series > .75, or if the
   Bartlett(√n) LRV / variance > 8.
4. Split-half EWC LRV stability: refuse if the ratio is outside the central 99% of
   F(ν_h, ν_h). The ratio is exactly F under i.i.d. Gaussian data.
5. Hill tail index: refuse the mean if < 2.2, the Sharpe ratio if < 3.5.
6. Report the minimum detectable effect and label non-rejections that are underpowered.

Diagnostics cannot prove stationarity or finite moments. The screen only refuses detectable
violations, and its own effect on inference is measured as post-screen size among datasets that
pass.

**Calibration matrix.**
- In scope: the 10 1C.3 DGPs.
- Out of scope: AR(.6), AR(.9), t3, AR-t5, persistent GARCH, near-IGARCH, χ²(4).
- n = 252, 1000; mean and Sharpe; N = 4000.

## E. Unified governance

One versioned capability registry for every procedure records:
- estimand, definition and assumptions;
- inputs and sample sizes;
- dependence scope and qualification scope;
- gates, refusals and compute;
- version, evidence and status.

A fail-closed request interface serves Phase 2: registration verified, pre-2024 boundary,
eligibility screen, capability status. Unqualified methods return **exploratory** results that
cannot be used as authoritative discoveries or for promotion.

## Criteria

These are copied verbatim from `prereg.CRITERIA`. Each candidate is classified against its own
pre-registered criterion. Every outcome is preserved.

- **Alpha:** development-supported if every in-scope cell (16) meets all of:
  - size, two-sided and one-sided coverage point estimates inside the 1C.3 windows;
  - zero refusals;
  - no estimate more than 2 MC SE outside the confirmation-feasible windows
    [.0455, .0545] / [.9455, .9545].

  Stress cells are reported, never gating.
- **Tail calibration:** a level a is development-calibrated if, in every cell, the rejection rate
  point estimate is ≤ 1.2a and its pointwise one-sided 95% CP upper bound is ≤ 2a.
- **FWER procedures:** point estimate ≤ .05 + 2 MC SE and one-sided 95% CP upper bound ≤ .06, in
  every cell.
- **FDR procedures:** point estimate ≤ .05 + 2 MC SE in every cell.
- **Selection (HOLDOUT):** complete-null rejection rate ≤ .05 + 2 MC SE in every cell, and holdout
  estimate bias within 2 MC SE. NAIVE and HOLDOUT_REUSE5 are reported as failure demonstrations.
- **Eligibility screen:**
  - in-scope pass rate ≥ .90 in every in-scope cell;
  - AR(.9) pass rate ≤ .10;
  - post-screen D2 size in [.04, .06] and coverage in [.935, .965] in every in-scope cell;
  - post-screen pipeline size ≤ .07 among passed datasets in every out-of-scope cell with pass
    rate ≥ .10 (others reported).
