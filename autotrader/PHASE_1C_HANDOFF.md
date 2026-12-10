# Phase 1C handoff (documentation only; nothing here is implemented)

Phase 1B leaves every inferential claim quarantined. Trade permutation, IID
bootstrap, per-trade annualization and overlapping-window pass rates carry no
authority. Sequential segments are descriptive partitions of one fixed replay.
Phase 1C must supply calibrated replacements before any diagnostic can support
significance, validation success or promotion.

## Statistical scope

1. Valid null hypotheses. Define the null explicitly, for example "no edge
   after costs relative to a stated benchmark". Construct it on the evaluation
   grid with the same execution model, not by reordering realized trade PnL.
2. Dependence-aware inference. Use block or stationary bootstrap with
   documented block-length selection, or HAC/Newey-West standard errors, on
   fixed-grid returns. Report effective sample size.
3. Fixed-grid net-return Sharpe. Compute it on calendar-grid net returns after
   costs and funding, with annualization by the grid's bars per year. Use a
   Sharpe standard error that accounts for skewness, kurtosis and
   autocorrelation.
4. Statistical power and minimum detectable effect. Before running, state the
   effect size each protocol can detect at its sample length. Reject protocols
   that are underpowered.
5. Multiple testing. Count effective trials across the journal, including
   failed, retried and abandoned attempts. Apply the deflated Sharpe ratio and
   probability of backtest overfitting (CSCV), plus family-wise or FDR control
   across protocols.
6. Purged walk-forward with embargo. Use genuine re-estimation per fold, with
   purging of overlapping labels and an embargo after each test fold. This is
   distinct from Phase 1B fixed-replay segments.
7. Benchmarks. Compare with buy-and-hold, an equal-weight universe and
   risk-matched passive exposure on identical grids and costs.
8. Negative controls and planted signals. Run randomized-signal and
   label-shuffled negative controls, which must not pass. Run synthetic planted
   edges of known size, which must be detected at the stated power.
9. Verification. Add statistical-property tests (coverage of intervals under
   simulated nulls, type I error rates) and mutation testing of the inference
   kernels themselves.

## Deployment prerequisites (unchanged, outside Phase 1C statistics)

- External custody: an independently operated custody host, signer and
  protected read-only volume.
- Retention: independent journal checkpoint retention, and restore drills.
- Point-in-time universes: no survivorship in instrument selection.
- Costs: realistic commissions, spreads, borrow fees, funding, execution
  latency, liquidity, market impact and capacity limits.
- Broker routing: it stays locked until Phase 9 approval. The dormant Futu
  dual-size semantics need review.

## Interfaces Phase 1C will touch

- `agent/backtest/diagnostic_schema.py` `QUARANTINE`, `HISTORICAL_STATUS` and
  `VERSION`. Replacements need a new method name and version, not a reuse of
  the quarantined names.
- `autotrader/simulator.py` `VALIDATION_METHODS` and
  `incomplete_validation_methods`. These fail closed today.
- `autotrader/validation_custody.py` `_private_diagnostics`.
- The `gate_passed` field. It is always false, and any future gate must come
  from calibrated inference.
