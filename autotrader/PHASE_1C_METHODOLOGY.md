# Phase 1C statistical methodology

Scope: deterministic statistical tools in `autotrader/stats/`, governed by
the protocol in `PHASE_1C_STATISTICAL_PROTOCOL.md` (version 1C.2; the
digest is in `protocol.protocol_digest()`). No language model computes,
judges or overrides any quantity described here. Every method returns
either a result or a `StatisticalRefusal(status, reason)`, whose status is
one of `unavailable`, `insufficient_evidence`, `assumption_violation` or
`calibration_failure`.

## A. Returns and estimands (`returns.py`)

**Periodic net return.** For marks `E_0 = initial capital` and
`E_1..E_n` (scored equity after fees and financing), the return is
`r_t = E_t / E_{t-1} - 1`, for t = 1..n. The first scored return, against
initial capital, is included. Any `E_t <= 0` (insolvency) refuses with
`assumption_violation`, because returns past ruin are undefined.

**Distinct estimands.**
- Expected periodic return: `mu = E[r_t]`, estimated by the sample mean.
- Compound (geometric) return: `prod(1 + r_t) - 1`.
- Trade expectancy: mean net PnL per closed trade, computed as
  `gross_pnl - entry fee - exit fee`. Its unit is currency per trade, not
  per period, and it is never used as `mu`.
- Excess return: `r_t - rf_p`, where `rf_p = (1 + rf_annual)^(1/P) - 1`
  and `rf_annual` is 0 by protocol.
- Benchmark-relative return: `r_t - b_t` on the identical grid.
- Sharpe: `mean / sd` (ddof 1), per period.
- Sortino: `mean(r - target) / DD`, with downside deviation
  `DD = sqrt(mean(min(r - target, 0)^2))` and target 0.
- Maximum drawdown: computed on `E_0..E_n`.

**Annualization.** `P = (n - 1) / elapsed years`, where elapsed years are
measured in 365.25-day units between the first and last scored marks.
`P` therefore comes from the observed calendar span, never from a bar
count, and a 5-minute series does not gain information about the mean
from its bar count. Two scalings are reported and labelled:
- IID scaling: `mean·P`, `sd·sqrt(P)` and `SR·sqrt(P)`, valid only under
  serial independence.
- Dependence-adjusted scaling: the long-run variance replaces `sd^2`.

**Long-run variance (Newey & West 1987).**
`LRV = g_0 + 2 Σ_{k=1..L} (1 - k/(L+1)) g_k`, with `g_k` the
1/n-normalised autocovariance. The default bandwidth is
`L = floor(4 (n/100)^(2/9))` (Newey & West 1994). For sensitivity, the
Andrews (1991) AR(1) plug-in bandwidth, `L = 0` and `L = 2×` the default
are also reported. The effective sample size is `n_eff = n·s^2 / LRV`.

**Sharpe standard error.** This uses the influence function
`psi_t = z_t - (SR/2)(z_t^2 - 1)`, where `z_t = (r_t - mean)/sd`. The
standard error is `SE(SR) = sqrt(LRV(psi)/n)`. Under IID data it reduces
to Mertens (2002): `sqrt((1 + SR^2/2 - γ3·SR + (γ4-3)/4·SR^2)/n)`
(Lo 2002; Mertens 2002).

**Refusals.** The following cases refuse explicitly rather than return a
number:
- non-finite values;
- `n < 60`;
- zero variance;
- insolvency;
- a missing benchmark;
- misaligned grids.

## B. Hypothesis tests (`inference.py`)

Five claims are tested separately and are never substituted for one
another:
- positive expected return: `H0: mu <= delta`;
- benchmark outperformance: `H0: E[r - b] <= delta`;
- risk-adjusted: `H0: SR <= SR0`;
- predictive signal: tested only by a causal rerun;
- economic viability: `H0: E[r - b] <= delta_econ`, with `delta_econ`
  defaulting to 2% per year. The per-period threshold is the arithmetic
  `delta_annual / P`, which matches the arithmetic-mean estimand. The
  risk-free rate, by contrast, is converted with compounding.

**Prerequisites.** Any test refuses with `assumption_violation` when
`|rho_1| > 0.5`, and with `insufficient_evidence` when `n_eff < 30`.

**HAC mean test.** `t = (mean - delta)/sqrt(LRV/n)`. The one-sided
p-value is `1 - F_{t(n-1)}(t)`. A two-sided 95% CI and a one-sided lower
bound are also reported.

**Stationary bootstrap (Politis & Romano 1994).** Blocks have geometric
length with mean `b`. By default `b` is the Politis & White (2004)
automatic length with the Patton, Politis & White (2009) correction,
capped at `min(3·sqrt(n), n/3)`. The null is recentred:
`p = (1 + #{mean* - mean >= mean - delta}) / (B + 1)`. The CI is the
percentile interval.

**Sharpe test.** `t = (SR - SR0)/SE_HAC(SR)`.

**Signal randomization.** The signal is shifted circularly by a uniform
lag `k` in `[min_shift, n - min_shift]`, and **the strategy is rerun on
the shifted signal**. A circular shift keeps the signal's own
autocorrelation and the asset path intact while breaking alignment. The
p-value is `(1 + #{stat_k >= stat}) / (R + 1)`. Trade-order permutation
is never used: it destroys dependence and does not rerun the strategy.

## C. Power and sample adequacy (`power.py`)

- **IID analytic power.** One-sided power is
  `1 - F_{t(n-1), ncp}(t_{1-α})`, where the noncentrality parameter is
  `ncp = d·sqrt(n)` and `d` is the per-period effect divided by sd.
- **MDE.** The minimum detectable effect is found by root-finding. A
  dependence factor `(1+ρ)/(1-ρ)` for AR(1) inflates the variance.
- **MinTRL.** From Bailey & López de Prado (2012):
  `MinTRL = 1 + (1 - γ3·SR + (γ4-1)/4·SR^2)·(z_{1-α}/(SR - SR*))^2`.
- **Dependence-aware power.** Estimated by simulating AR(1) data through
  the actual HAC test, with Monte Carlo standard errors reported.
  Refusals are counted, never dropped.
- **Training durations.** Counted from exchange calendars inside the
  authorized training bounds, without reading any observation.
- **Non-significance.** Reported as "insufficient evidence" unless the CI
  upper bound lies below the economic threshold. Only then is it reported
  as evidence of absence. No universal 80% power requirement is imposed.

## D. Multiple testing and adaptive search (`multiplicity.py`)

**Research families.** A family is predeclared in experiment metadata
with a name, search budget, selection protocol and hypothesis scope.
`search_history` reads the whole append-only journal for every
experiment in the family. History therefore never resets, and a changed
declaration refuses. It reports these quantities separately:
- recorded attempts (intents) and retries;
- unique hypotheses (`hypothesis_id`);
- completed evaluations, split into successful, failed, interrupted and
  abandoned;
- proposals by origin, LLM proposals and generations;
- an adaptivity flag;
- whether the budget is exhausted;
- a digest.

**Corrections.**
- Bonferroni and Holm (1979).
- Benjamini–Hochberg (1995), which refuses unless independence or PRDS
  is declared.
- Benjamini–Yekutieli (2001), valid under arbitrary dependence.
- Romano & Wolf (2005) step-down max-t. All strategies share one set of
  stationary-bootstrap indices, so the cross-strategy correlation is
  preserved.

**Effective trials.** Two eigenvalue-based estimates are reported: Li & Ji
(2005), `Σ I(λ>=1) + (λ - floor(λ))`, and Nyholt (2004),
`1 + (M-1)(1 - Var(λ)/M)`.

**Limits.** Fixed-family corrections control error only for the
predeclared family. They do not control error over unrestricted adaptive
research. Under amendment 1C.2, governance adjusts over the predeclared
budget, because adjusting by the count tried so far fails under adaptive
stopping (see the protocol). Independent confirmation is always required.

## E. PSR, DSR and PBO (`overfitting.py`)

**PSR.** `PSR(SR*) = Φ((SR - SR*)·sqrt(n-1) / sqrt(1 - γ3·SR + (γ4-1)/4·SR^2))`,
with `γ4` the non-excess kurtosis and SR per period (Bailey & López de
Prado 2012).

**DSR.** The PSR evaluated at
`SR0 = sqrt(V[SR_trials])·((1-γ)·Φ^-1(1 - 1/N) + γ·Φ^-1(1 - 1/(N·e)))`,
where γ is the Euler–Mascheroni constant (Bailey & López de Prado 2014).
`dsr_sensitivity` reports the DSR under each defensible N: attempts,
unique hypotheses, completed evaluations, Li–Ji and Nyholt.

**Assumptions** (stated in every result): IID returns and asymptotic
normality of SR. The DSR is not dependence-robust.

**PBO (CSCV; Bailey, Borwein, López de Prado & Zhu 2017).**
- The aligned T × N matrix is split into S = 10 blocks. Each of the
  C(10,5) = 252 splits picks the in-sample best strategy by Sharpe and
  records `logit(ω)`, where ω is its average-tie out-of-sample rank
  divided by (N + 1). `PBO = P(logit <= 0)`.
- Also reported: in-sample ties, the probability of an out-of-sample
  loss, and the slope of out-of-sample performance on in-sample
  performance.
- Refusals: missing values (no imputation), constant columns, fewer than
  five rows per block, and more splits than the budget.
- PBO diagnoses selection overfitting only. It is not evidence of
  profitability. On an adaptive population (GA lineages) the candidates
  are not exchangeable, so PBO is indicative only.

## F. Purged walk-forward (`walkforward.py`)

- Splits are expanding or rolling. Row t's features are known at t, and
  its label covers returns t+1..t+h.
- **Purging** drops training rows with `t + h >= test_start - embargo`.
  The **embargo** is an extra gap (López de Prado 2018, ch. 7).
- Each fold fits standardisation and model parameters **only on its
  purged training rows**. Nested selection runs an inner walk-forward
  that is confined to the outer training span.
- Positions at t earn `r_{t+1}`, net of turnover cost.
- Split definitions and fitted model states are digest-bound.
- `future_perturbation_check` verifies that early folds do not change
  when later data are replaced.
- Results are labelled `internal_development_folds_not_external_confirmation`.
  This differs from the Phase 1B `fixed_replay_segments_no_retraining`
  diagnostic, which segments one fixed replay.

## G. Benchmarks (`benchmarks.py`)

- All benchmarks use one causal convention: weights at t earn the asset
  return at t + 1, and turnover cost is charged in the t + 1 return.
- The benchmarks are: cash, drifting equal-weight buy-and-hold,
  long-only momentum and mean reversion with explicit warmup, and
  randomized exposure controls. The controls are circular shifts of the
  candidate's own weight path, so they keep its exposure and turnover.
- Factor attribution is OLS with Newey–West HAC covariance. It separates
  market exposure (betas) from candidate-specific alpha.

## H. Calibration (`calibration.py`)

- **DGPs.** All have unit variance:
  - IID Gaussian and Student-t;
  - AR(1) with ρ = ±0.3 (required) and +0.6 (stress);
  - GARCH(1,1) with α = 0.05, β = 0.90;
  - regime switching and nonstationary drift (stress);
  - planted effects of 0.05, 0.10 and 0.15 sd;
  - pure-noise selection;
  - sequential adaptive search;
  - correlated multistrategy nulls with ρ = 0, 0.5 and 0.9.
- **Judging.** Tolerances are as in the protocol:
  - size `<= α + 3·sqrt(α(1-α)/R)`;
  - coverage `>= 0.95 - 3·sqrt(0.95·0.05/R)`;
  - analytic-versus-simulated power `<= 3·SE + 0.03`;
  - PBO.
- **Authority.** A test gains authority at sample size n only if **every**
  required and power-coverage cell passes at n. Stress, sensitivity and
  seed-replicate rows never grant authority. Calibration status is bound
  to the protocol digest.

## I. Governance (`diagnostics.py`)

Statistical records, version 1, bind the following:
- protocol version and digest;
- candidate, cohort, dataset, runtime and evidence digests;
- research family and search-history digest;
- method configuration and seeds.

They keep these fields separate:
- computation status;
- calibration status;
- raw and family-adjusted p-values;
- significance;
- economic viability;
- research eligibility, which is always `development_evidence_only`.

External validation is `disabled` and live eligibility is `False`.
`verify_statistical_record` refuses any record asserting otherwise, and
any record claiming significance without completed, calibrated,
family-accounted inference. Phase 1B v1 and v2 diagnostics are untouched.

## Execution environment

All tests, calibration and power runs execute under
`env-setup-evidence/harness/offline-run-fs.sh`, which provides the
following isolation:
- user, mount, network and PID namespaces;
- a hidden real home (no credentials or dotfiles);
- tmpfs over `/mnt`, `/run/WSL` and `/root`;
- read-only venv, interpreter and harness;
- `env -i`, `AUTOTRADER_LLM_DISABLE=1` and pytest-socket;
- the always-on research lock, which blocks broker writes.

These controls are enforced by the environment. They do not rely on MCP
`readOnlyHint` annotations or provider date filtering. The Phase 1B
loader guard additionally refuses protected-window requests and
protected rows.

## References

- Andrews, D. (1991). Heteroskedasticity and autocorrelation consistent covariance matrix estimation. *Econometrica* 59.
- Bailey, D. & López de Prado, M. (2012). The Sharpe ratio efficient frontier. *J. Risk* 15.
- Bailey, D. & López de Prado, M. (2014). The deflated Sharpe ratio. *J. Portfolio Management* 40.
- Bailey, D., Borwein, J., López de Prado, M. & Zhu, Q. (2017). The probability of backtest overfitting. *J. Computational Finance* 20.
- Benjamini, Y. & Hochberg, Y. (1995). *JRSS B* 57. Benjamini, Y. & Yekutieli, D. (2001). *Annals of Statistics* 29.
- Holm, S. (1979). *Scandinavian J. Statistics* 6.
- Kiefer, N. & Vogelsang, T. (2005). A new asymptotic theory for HAR tests. *Econometric Theory* 21 (Phase 2 remedy candidate).
- Li, J. & Ji, L. (2005). *Heredity* 95. Nyholt, D. (2004). *Am. J. Human Genetics* 74.
- Lo, A. (2002). The statistics of Sharpe ratios. *Financial Analysts Journal* 58. Mertens, E. (2002). Working paper, Univ. Basel.
- López de Prado, M. (2018). *Advances in Financial Machine Learning*, ch. 7, 11–12.
- Newey, W. & West, K. (1987). *Econometrica* 55. Newey, W. & West, K. (1994). *Review of Economic Studies* 61.
- Patton, A., Politis, D. & White, H. (2009). *Econometric Reviews* 28. Politis, D. & White, H. (2004). *Econometric Reviews* 23.
- Politis, D. & Romano, J. (1994). The stationary bootstrap. *JASA* 89.
- Romano, J. & Wolf, M. (2005). Stepwise multiple testing as formalized data snooping. *Econometrica* 73.
