# Batch 7 · Strict diagnostic records

The managed advanced methods are permutation of realized trade P&L, bootstrap
of conventional marked-equity returns, and the existing sequential window
summary. They run within validation custody on the already verified execution
artifact. Diagnostic records are durably stored and replayed in custody before
the receipt is completed. Completion of execution does not imply completion of
each diagnostic. A method failure or unavailable input remains an explicit
record in the bundle. The receipt contains no metrics or private digest.

Each record has schema version 1, method, status, exact method configuration,
sample count, annualization, input-series SHA-256, identity binding, metrics
and error. Managed identity includes exact candidate, attempt, cohort,
execution-evidence and runtime identities. The input-series digest binds the
full ordered equity marks, initial capital and closed trade inputs.
Stand-alone backtest diagnostics share the schema but are unbound and cannot
satisfy a managed completion check. Managed completion requires replay from
the retained source, including exact candidate and evidence context.

Statuses are completed, unavailable (sample or denominator cannot support the
method), failed (malformed input/configuration or method exception), incomplete
(kernel output does not fulfill its schema), and inapplicable (unsupported
method). Noncompleted records carry null metrics and an explicit reason. A
producer declaration of completed is insufficient. Receivers validate required
fields and types, and reproduce managed records from original inputs.

| Method | Required metric domains and units | Computational floor |
| --- | --- | --- |
| Permutation | Finite unitless Sharpe and percentiles, ordered percentiles, nonnegative Sharpe dispersion, drawdown fraction from -1 to 0, probabilities in [0,1] consistent with simulation count, observed trade count equal to sample count | Three realized trades, distinct P&Ls, positive equity under the worst ordering |
| Bootstrap | Finite unitless Sharpe, ordered lower/median/upper bounds, probability in [0,1] consistent with bootstrap count, confidence strictly in (0,1) equal to configuration | Five observed conventional returns with nonzero dispersion |
| Walk forward | Exact ordered window and count, finite return/drawdown fractions and Sharpe, win rates consistent with counted trades, profitable-window share and per-window summary consistency | Three marks per window with nonzero return dispersion |

The annualization and resampling kernels retain their diagnostic conventions.
Permutation uses the existing fixed 252 convention. Bootstrap and walk forward
record the supplied comparison interval's annualization. These checks establish
computational sufficiency rather than statistical power. They do not calibrate
Sharpe, confidence intervals, null distributions, benchmarks, multiple tests
or any confirmatory significance threshold. No automatic promotion or live
authorization arises from these records.
