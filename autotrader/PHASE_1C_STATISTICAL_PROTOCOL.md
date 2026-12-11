# Phase 1C statistical protocol (version 1C.2; amends 1C.1)

This protocol was committed before any Phase 1C statistical implementation.
The machine-readable copy is `autotrader/stats/protocol.py` (`PROTOCOL`). Every
diagnostic binds to `protocol_digest()`. A criterion changed after results are
observed is a new protocol version and requires a new, separately recorded
calibration run. Results are never re-judged retroactively.

## Estimands

All returns come from retained, reconstructible execution evidence on the
scored cohort grid.

| Quantity | Definition |
| --- | --- |
| Period return | r_t = E_t / E_{t-1} − 1, t = 1..n, with E_0 = initial capital. The first scored return is included. Fees, slippage and financing are already in the retained equity. |
| Expected net return | μ = E[r_t] per scored period (arithmetic). |
| Trade expectancy | Mean net round-trip PnL divided by initial capital. This is a different estimand: it is indexed by irregular trades, not periods. It is reported descriptively and never tested. |
| Excess return | x_t = r_t − rf_t, with rf_t = (1 + rf_annual)^(1/P) − 1. The default is rf_annual = 0; any other value is declared per family. |
| Benchmark-relative return | d_t = r_t − b_t on identical timestamps, capital and cost conventions. |
| Sharpe | SR = mean(x) / sd(x), ddof = 1, per period. |
| Sortino | Target τ = rf_t. Downside deviation is sqrt(mean(min(r − τ, 0)²)) over all n periods. |
| Drawdown | 1 − E_t / max(E_0..E_t). |
| Annualization | P = observed scored periods per calendar year (n divided by elapsed 365.25-day years). |

Annualized quantities:

- Arithmetic annual return: μP.
- Realized compounded growth: (E_n / E_0)^(P/n) − 1. This is reported separately and is never presented as μP.
- IID-scaled volatility: sd·√P, labelled as IID-scaled.
- Long-run volatility: √(LRV·P), using the HAC long-run variance. This is the figure reported when serial dependence is material.

Square-root scaling is never applied to irregular trade sequences or
overlapping holding periods. Intraday bar counts are not treated as
independent observations; effective sample size is n·σ²/LRV.

## Hypotheses (distinct claims, never interchangeable)

| Claim | Test |
| --- | --- |
| Positive expected return | H0: E[r] ≤ δ against H1: E[r] > δ |
| Benchmark outperformance (primary) | H0: E[d] ≤ δ against H1: E[d] > δ |
| Risk-adjusted performance | H0: SR ≤ SR0 against H1: SR > SR0 |
| Predictive signal | H0: signal timing carries no information. The causal signal is circularly block-shifted and the strategy is rerun. |
| Economic viability | H0: E[d] net of all costs ≤ δ_econ |

- δ ∈ {0, 2%, 5%} per year, converted to per-period values as δ/P.
- The default economic threshold is 2% per year.
- SR0 ∈ {0, 0.5} annual, converted by dividing by √P.
- The one-sided α is 0.05, and the family α is 0.05.

## Methods and assumptions

| Method | Assumptions | Refused when |
| --- | --- | --- |
| HAC mean t-test (Newey–West Bartlett, NW-1994 bandwidth, t(n−1)) | Weak stationarity, short-memory mixing, finite fourth moments | n < 60, n_eff < 30, \|ρ1\| > 0.5, non-finite inputs, zero variance, insolvency |
| Stationary bootstrap (Politis–Romano 1994; block length from Politis–White 2004 with Patton–Politis–White 2009 correction; null recentred at δ; 999 resamples) | Stationary, weakly dependent | Same as the HAC test |
| HAC Sharpe test (influence function ψ = z − SR/2·(z² − 1)) | As HAC, plus a finite eighth moment for valid variance | Same as the HAC test |
| PSR / DSR (Bailey & López de Prado 2012, 2014) | IID and asymptotic. Not dependence-robust. | n < 60 |
| Multiple testing: Bonferroni, Holm, BH (PRDS only), BY, Romano–Wolf step-down max-t (joint stationary bootstrap) | Fixed, predeclared family | Undeclared family |
| PBO via CSCV (Bailey, Borwein, López de Prado & Zhu 2017) | Aligned T×N matrix of comparable returns on one cohort; S = 10 blocks, 252 splits | Missing or invalid columns, or fewer than 2 strategies |

## Calibration

The required in-assumption cases, which determine authority:

- IID Gaussian;
- Student-t with 5 degrees of freedom;
- AR(1) with ρ = ±0.3;
- GARCH(1,1) with α = 0.05 and β = 0.90;

each at n ∈ {252, 504, 1000}.

The stress cases are documented and confer no authority: AR(1) with ρ = 0.6,
n = 126, Student-t with 3 degrees of freedom, regime switching and
nonstationary drift.

The tolerances were fixed before any run. R is the number of Monte Carlo
replications.

| Check | Criterion |
| --- | --- |
| Size | p̂ ≤ α + 3·√(α(1−α)/R). A rate p̂ < α/2 is reported as conservative, not as a failure. |
| 95% CI coverage | ĉ ≥ 0.95 − 3·√(0.95·0.05/R) |
| IID power agreement | \|p̂ − p_analytic\| ≤ 3·√(p(1−p)/R) + 0.03 |
| FWER of multiple-testing procedures, and false-positive rate of DSR under pure-noise selection | ≤ α + 3·√(α(1−α)/R) |
| PBO under pure noise | \|mean PBO − 0.5\| ≤ 0.10 |
| PBO with one planted strategy | mean PBO ≤ 0.25 |

Replications:

| Method group | R |
| --- | --- |
| Analytic statistics | 2,000 |
| Bootstrap methods (499 resamples each) | 1,000 |
| Multiple-testing procedures | 1,000 |
| DSR | 2,000 |
| PBO | 200 |
| Signal-randomization | 300 |

At R = 1,000 the size criterion allows at most 0.0707, a Monte Carlo
standard error of 0.0069.

Seeds:

- The base seed is 20261209.
- The reproducibility seed set is {20261209, 1729, 31337}.
- Every result records its seed.

A method is calibrated only within the required cases it passed. A failure in
a required case makes that method unavailable for inferential authority in
that domain. Calibration failures are reported, not tuned away.

## Governance

Each diagnostic separately reports:

- computation status: completed, unavailable, insufficient_evidence,
  assumption_violation or calibration_failure;
- calibration status;
- statistical significance;
- economic viability;
- research eligibility.

No p-value, Sharpe ratio, DSR or PBO value alone authorizes anything. External
validation and live eligibility stay disabled. Inferential claims require a
predeclared research family, a search budget, a selection protocol and
independent confirmation. Search history is never reset when a new
optimization run begins.

## Amendment 1C.2 (disclosed after the 1C.1 preliminary calibration)

The 1C.1 preliminary calibration run (223 cells, protocol digest
`4c48732b…`, retained in the review package as `calibration-1C.1-preliminary/`)
showed that the governance family adjustment, Bonferroni over the
*cumulative count of hypotheses tried so far*, is invalid under adaptive
stopping. A sequential pure-noise search that stops at its first
`p <= 0.05` and then applies that adjustment had a false-discovery rate
of **0.157** (bound 0.064, R = 2000). With an unbounded search the
probability is roughly α·H_k (about 0.18 for k = 20), because the
multiplier is only as large as the search happened to be when it
stopped.

Change: the governance adjustment uses
`max(predeclared search budget, cumulative unique hypotheses)`, and the
adaptive calibration cell is judged on that procedure. The withdrawn
procedure is still measured and reported in every run.

This amendment **only tightens inference**. No tolerance, replication
count, DGP, case list, seed or sample size changed. Every other 1C.1
failure (the HAC and stationary-bootstrap mean tests and the HAC Sharpe
test under AR(+0.3), and the HAC Sharpe test under Student-t5 at
n = 252) stays a calibration failure and is reported unchanged. Those
methods keep no inferential authority in the failed domains. No
bandwidth, block length or reference distribution was retuned in
response.
