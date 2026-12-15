# Phase 3 Specification — Addendum 002 (DRAFT for founder review; not in effect)

This addendum supersedes Addendum 001 §A2–A3 where they conflict. Addendum 001 §A1 and §A5 stay pending as
drafted. Evidence for it:
- `autotrader/phase3_completion/05_INFERENCE_CALIBRATION.md` (IC-1, IC-2; synthetic, pre-declared);
- `03_DATASET_QUALIFICATION.md`;
- `09_PORTFOLIO_AND_CAPITAL_EFFICIENCY.md`.

## A. Estimator applicability (inference procedure for alpha and mean tests)

1. **Default.** Estimate the alpha of a strategy relative to its benchmark with a **Dimson regression on benchmark
   lags 0–2**. Studentize the intercept with **AR(1)-prewhitened Andrews HAC** and use normal critical values.
   **Refuse** when the lag-1 autocorrelation of the intercept's influence series exceeds **.7**. Under refusal the
   test result is "not testable", never "insignificant".
   - `DIMSON2:EWC_T|rho<=.7` is an approved alternative (also valid in every IC-2 cell where it does not refuse).
     A family must declare its choice at registration.
   - Mean-return tests use the same procedure with a zero benchmark.
2. **Disqualified data shapes** (no procedure is calibrated at n ≤ 1,095):
   - series whose influence autocorrelation exceeds .7, i.e. near-unit-root or strongly persistent returns;
   - overlapping-horizon returns.

   Strategies with holding period h > 1 period are tested on **non-overlapping h-period returns**.
3. **Not admissible for formal inference:**
   - OLS-IID, NW with a fixed lag, NW-Andrews without prewhitening, and ungated EWC;
   - subsampling with b = n^⅔ and the circular block bootstrap with the AR(1) block rule. These failed IC-1
     under moderate dependence.
4. **Phase 1C.4/1C.5 confirmations** are unaffected. They confirm EWC_T in its development-supported scope. This
   clause only governs which procedure Phase 3 families may register. A family using the new default needs that
   procedure's own confirmation before holdout use (spec §12.6). Until then its results are development
   evidence only.
5. **Registered families are not re-evaluated.** PC-M6-001 used synchronous EWC_T. Its rejection stands and is
   not recomputed under this clause.

## B. Non-latency intraday research

This clause carries Addendum 001 §A1 forward unchanged. The founder still chooses Option A (minimum hold of 60
minutes) or Option B. Additions:
- **Overlapping returns.** For any holding period h longer than the sampling interval, inference uses
  non-overlapping returns or a procedure that IC-1 classifies as valid for the overlap class. In IC-1,
  `overlap20` belongs to the strong-dependence class.
- **Stale and irregular quotes.** Bars without trades (quote mid-prices) are flagged. A series with more than 30%
  stale bars at the decision frequency must be aggregated to a coarser frequency before testing. IC-1 results for the stale-price and irregular-interval DGPs are in clause A.
  Stale prices attenuate the measured beta, so alpha relative to the benchmark is reported with a Dimson-style
  lagged-beta check.

## C. Capital-efficient deployment versus long-term scalability

This clause replaces the single $100,000 C9 threshold. **C9a (gating):** minimum viable deployment capital. **C9b (reported, not gating):** scalability.
- **C9a** is the smallest capital level in {$500 … $1M} at which the registered gross edge exceeds total cost
  drag, using `phase3/capital_efficiency.py`: verified fees, declared spread and impact assumptions, and declared
  fixed costs. It must not exceed the founder's stated deployable capital. Addendum 001 proposes $10,000; the
  founder decides.
- **C9b** is the capacity at which net Sharpe halves, from `economics.capacity`.
- No return projection is ever made from C9a. Small-capital feasibility does not imply scalability.

Evidence available now (base costs):
- weekly crypto on Alpaca carries roughly 15% annual cost drag for majors and 26–240% for alts, rising with size;
- monthly large-cap equity and ETF rebalancing costs under 1.3% a year at all sizes.

Fixed live-data or platform fees are UNVERIFIED. At $99 a month they would cost 238% a year on $500 and 1.2% on
$100,000.

## D. Evidence-based asset-class prioritization (supersedes Addendum 001 §A3)

The research order is set by `hypothesis_inventory.priority` = plausibility × power at the target × executability
/ (1 + CPU-hours). The ordering uses:
- data spans (single-test MDE Sharpe at 80% power): crypto 3 y 1.44 (power .50 at Sharpe 1.0), equities 8 y .88,
  macro 34 y .43;
- the capital-efficiency evidence above.

The current order is: macro allocation (I1) > equity factors (G1) > crypto vol regime (E1) ≈ liquidity-screened
crypto trend (A2) > the rest.

Two caveats:
- the uniform Sharpe-1.0 target flatters macro, where realistic premia are 0.3–0.5; single-test power over 34 years is
  0.75 at Sharpe 0.4 and 0.54 at Sharpe 0.3;
- the decision is still that **equity and macro acquisition is the highest-value next step**, ahead of further
  crypto searches.

## E. Portfolio-level qualification

1. A portfolio of strategies is itself a registered candidate. Its weighting schemes (`phase3/portfolio.py`:
   equal, inverse-vol, diagonal risk parity, shrunk minimum variance) each count as one trial in the family budget.
2. Weights are estimated on training rows only (walk-forward; tested for no look-ahead). Equal weight and
   inverse volatility are the mandatory baselines. An optimized scheme must beat both out of sample, net of
   turnover costs.
3. The portfolio must pass C1–C11 itself. Each member must not be rejected. Any member whose residual
   correlation with another is ≥ 0.7 is merged before registration (redundancy).
4. Marginal contributions to risk and to alpha are reported. A member with negative marginal alpha contribution
   is removed only by a pre-registered rule, never after viewing out-of-sample results.

## F. Activation

This addendum is a DRAFT. Clauses B–E need founder approval. Clause A needs founder approval and becomes binding
for all formal inference after approval. Nothing here changes any registered criterion of an evaluated family.
