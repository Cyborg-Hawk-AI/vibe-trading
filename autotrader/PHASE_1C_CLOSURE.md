# Phase 1C: statistical calibration (closure for review)

Branch `phase1c-statistical-calibration`, based on the published Phase 1B
checkpoint `f23699f`. **Not pushed.** This document was written by the
implementation agent. It is not an approval: the methodology and
calibration evidence need independent review before any push.

## Outcome in one paragraph

The tools now separate evidence from noise in several respects:
- Multiple-testing control holds at the nominal rate under correlated
  nulls.
- The DSR removes the selection bias that makes naive PSR "detect" skill
  in 92% of pure-noise searches.
- PBO is about 0.5 on noise and about 0.11 when one strategy has planted
  skill.
- Signal randomization holds its size, and governance cannot confer
  validation or live authority.

The three return-inference tests (HAC mean, stationary-bootstrap mean
and HAC Sharpe) are, however, **not calibrated**. Under AR(+0.3) returns
they under-cover: CI coverage is about 0.91–0.93 against a 95% target,
and size reaches 0.064–0.075 at n = 252 and 504. The HAC Sharpe test also
under-covers under Student-t5 at n = 252. Under the predeclared authority
rule, none of the three has inferential authority at any sample size, so
every statistical record reports `calibration_failure` and sets no
significance.

Separately, the authorized training span (293 equity sessions) cannot
resolve economically plausible Sharpe ratios. The 80%-power MDE is an
annual Sharpe of about 2.3 under IID returns and about 3.2 under AR(0.3).

## Commits

| Commit | Content |
|---|---|
| `6439c19` | Protocol 1C.1 (estimands, hypotheses, thresholds, calibration criteria, budgets) |
| `d215aee` | A: returns, estimands, annualization, long-run variance, Sharpe SE |
| `4ea224f` | B: HAC, stationary-bootstrap and Sharpe tests; signal randomization; claim dispatcher |
| `e01a938` | C: power, MDE, MinTRL, CI precision, training durations |
| `21cd89d` | D: journal-backed search history and multiple-testing corrections |
| `7380635` | E: PSR, DSR, DSR sensitivity and CSCV PBO |
| `e1024fd` | F: purged, embargoed walk-forward with genuine refitting |
| `f52b568` | G: benchmarks, exposure controls and HAC factor attribution |
| `c68ff88` | H: calibration harness |
| `20ecb0f` | I: evidence-bound statistical records and governance |
| `363b848` | Protocol amendment 1C.2 (disclosed; only tightens) |
| `4d6be42` | H: calibration status from the 1C.2 run |
| `55a26aa` | Methodology, closure, limitations, traceability and handoff |
| `24a0e90` | Independent numerical references; per-method reference cards |
| this commit | Closure corrections (test and mutation counts) |

## Protocol changes after observing results

There was exactly one change, recorded as amendment **1C.2** in
`PHASE_1C_STATISTICAL_PROTOCOL.md`:
- Governance previously used Bonferroni over the number of hypotheses
  tried so far. Under adaptive stopping that procedure gave a
  false-discovery rate of 0.157.
- It was replaced by Bonferroni over max(predeclared budget, unique
  hypotheses), which gave 0.036.

No tolerance, replication count, DGP, case, seed or sample size changed.
No bandwidth, block length or reference distribution was retuned. The
1C.1 preliminary run is retained unchanged. The final run replays every
measured value of the preliminary run exactly: cell seeds depend on the
cell specification, not on the protocol digest.

## Calibration results (1C.2; R per protocol)

The full tables are in the review package
(`calibration/calibration_tables.md`, generated from the raw rows by
`harness/phase1c_tables.py`). This is a summary.

**Required H0 cells: size and coverage.**

| Test | IID | t5 | AR −0.3 | AR +0.3 | GARCH |
|---|---|---|---|---|---|
| HAC mean | pass at all n | pass at all n | pass at all n | **fail** at 252 and 504: coverage 0.926/0.922 (size 0.064 within its bound at 252; 0.068 at 504 exceeds it); pass at 1000 | pass at all n |
| Stationary bootstrap mean | pass at all n | pass at all n | pass at all n | **fail** at all n: coverage 0.912–0.922 (size 0.061–0.075; exceeds the bound only at 252) | pass at all n |
| HAC Sharpe | pass at all n | **fail** at 252: coverage 0.933; pass at 504 and 1000 | pass at all n | **fail** at 252: size 0.0725, coverage 0.929; pass at 504 and 1000 | pass at all n |

**Power cells.** Coverage fails under AR(+0.3) for all three tests at
every n. One stationary-bootstrap IID cell (n = 504, effect 0.05) fails
by a small margin, with coverage 0.928 against a floor of 0.929. With
about 200 judged cells at a 3-SE rule, one or two chance exceedances are
expected. It is reported as a failure regardless. The IID simulated HAC
power agrees with analytic noncentral-t power in every cell.

**Multiplicity (FWER, 20 strategies, n = 504).**

| ρ | Unadjusted | Holm | Romano–Wolf | BY |
|---|---|---|---|---|
| 0 | 0.672 | 0.058 | 0.053 | 0.017 |
| 0.5 | 0.340 | 0.030 | 0.050 | 0.010 |
| 0.9 | 0.133 | 0.008 | 0.043 | 0.008 |

All of these pass, against a bound of 0.071. BH under PRDS (not shown in the table) also stays within it. Romano–Wolf keeps its size
as correlation rises, while Bonferroni and Holm become conservative.

**Other procedures.**
- DSR false-positive rate after selecting the best of 50 noise
  strategies: 0.000, against 0.9225 for naive PSR.
- PBO: 0.508 on noise and 0.110 with planted skill.
- Budgeted adaptive search: 0.036, against 0.652 naive.
- Signal randomization: 0.050 (IID) and 0.040 (GARCH).
- Seed replicate sets: pass.

**Stress cells (no authority).**
- AR(+0.6): the prerequisite refuses at least 99% of replications.
  These are refusals, not false positives.
- n = 126: size 0.058–0.069.
- Regime switching, nonstationary drift and t3: size 0.044–0.068.

**Sensitivity.** Under AR(+0.3) at n = 252:
- HAC with bandwidth 0 has size 0.109 and coverage 0.862, which confirms
  the dependence correction is needed.
- The Andrews and doubled bandwidths reach 0.062–0.063, still above the
  bound.
- A bootstrap block of length 1 has size 0.123. Lengths 5 and 20 give
  0.078 and 0.061.

## Limitations and unresolved calibration failures

1. **Return inference is uncalibrated under moderate positive
   autocorrelation.** This is the documented finite-sample downward bias
   of kernel long-run variance estimators combined with
   normal or t(n−1) critical values. Candidate remedies include fixed-b
   critical values (Kiefer & Vogelsang 2005), pre-whitening, or a
   larger calibrated block length. Each must be predeclared in a new
   protocol version and recalibrated. None was tried here, to avoid
   tuning to pass.
2. **HAC Sharpe under heavy tails at n = 252** under-covers slightly.
3. **PSR and DSR assume IID returns.** They are calibrated only for IID
   selection; the t5 case is stress evidence. Dependent returns are not
   covered.
4. **PBO on GA populations is indicative only.** Candidates from adaptive
   lineages are not exchangeable.
5. **Signal randomization** assumes the strategy is a causal function of
   the signal and the market path, and that the circular shift breaks
   predictive alignment while preserving dependence. It is calibrated on
   two DGPs only.
6. **The walk-forward model library is deliberately minimal**
   (standardized ridge). Folds are internal development evidence only.
7. **Benchmarks** are long-only, equal-weight and a minimal set. Factor
   attribution uses only the factors supplied.
8. **The research budget is inadequate for the scale of effects in
   question.** On the authorized training span:
   - the 95% CI half-width on annual Sharpe is about 1.8;
   - power at a true annual Sharpe of 1.0 is about 31% (IID) and about
     22% (AR 0.3);
   - intraday bars do not reduce this, because the calendar span limits
     information about the mean.

   Non-significance on this span is **insufficient evidence**, not
   evidence of absence.
9. **The search history is only as complete as the journal.** Work
   outside the journal (notebooks, ad-hoc runs, LLM conversations) is
   not counted. Families must be declared before evaluation, and an
   undeclared family yields no inference.
10. **Calibration covers stationary DGPs on a per-period scale.** Real
    returns can combine several stress features at once.

## Verification

- **Unit, reference and property tests:** 79 tests in
  `autotrader/tests/test_stats_*.py`. They include:
  - hand-computed references: NW LRV, the Mertens SE, PSR, E[max SR] for
    N = 100 (2.5314), Holm, BH and buy-and-hold drift;
  - independent references: the scipy noncentral t, and the analytic
    versus simulated power agreement;
  - boundary and refusal cases;
  - future-perturbation and leakage probes, including detection of a
    deliberately leaky pipeline;
  - deterministic replay of every calibration runner.
- **Independent numerical cross-checks** (`test_stats_references.py`):
  - the Bartlett LRV against a brute-force quadratic form and the
    analytic AR(1) limit;
  - the Sharpe SE against the Monte Carlo dispersion of the estimator;
  - E[max SR] against simulated maxima;
  - PSR uniformity under its null;
  - the stationary-bootstrap block law and the variance of the mean.
- **Safeguard mutations:** `harness/stats_mutations.py`. All 17 mutations
  are killed, and the unmutated baseline passes. S17 covers the 1C.2
  budget term. The targets cover:
  - initial return, insolvency, HAC dependence, bootstrap recentring and
    the dependence prerequisite;
  - Holm monotonicity, the BH justification and history reset;
  - DSR multiplicity and PBO imputation;
  - purging and benchmark look-ahead;
  - significance without calibration, the live-eligibility guard,
    calibration-protocol binding and family adjustment.
- **Final integrated regression:** run on the exact completed checkpoint
  and compared with the Phase 1B baseline. Results are in the review
  package (`logs/`).

## Traceability matrix

| Requirement | Implementation | Evidence |
|---|---|---|
| Committed protocol before implementation | `protocol.py`, protocol doc (`6439c19`) | digest in every record; amendment 1C.2 |
| A: returns, initial return, accounting | `returns.ReturnSeries`, `from_evidence` | `test_stats_returns`; S1, S2 |
| A: estimands, risk-free rate, benchmark, Sortino, drawdown | `returns.summarize` | `test_stats_returns` |
| A: frequency-aware and dependence-adjusted annualization | `periods_per_year`, `long_run_variance`, `sharpe_standard_error` | `test_stats_returns`; power report |
| A: undefined and insolvent cases | `check_series`, `StatisticalRefusal` | refusal tests |
| B: H0 E[r − b] ≤ δ; five claims | `inference.evaluate_claim` | `test_stats_inference` |
| B: HAC and null-centred stationary bootstrap | `hac_mean_test`, `bootstrap_mean_test` | calibration; S3, S4 |
| B: causal signal randomization with rerun | `signal_randomization_test` | calibration signal cells |
| B: refusal on violated prerequisites | `check_prerequisites` | AR(0.6) stress; S5 |
| C: power, MDE, MinTRL, CI precision, durations | `power.py` | `power/` tables and curves |
| C: insufficient evidence versus absence | `interpret_nonsignificance` | `test_stats_power` |
| D: journal accounting, no reset | `multiplicity.search_history` | `test_stats_multiplicity`; S8 |
| D: Holm, Bonferroni, BH (justified), BY, Romano–Wolf | `multiplicity.py` | FWER calibration; S6, S7 |
| D: adaptive-search limits | protocol 1C.2; `statistical_record` | adaptive cell; S16 |
| E: PSR, DSR, sensitivity, assumptions | `overfitting.py` | DSR cells; S9 |
| E: CSCV PBO, ties, missing data, cost | `probability_of_backtest_overfitting` | PBO cells; S10 |
| F: purging, embargo, refit, nested selection, leakage | `walkforward.py` | `test_stats_walkforward`; S11 |
| G: benchmarks, exposure controls, attribution | `benchmarks.py` | `test_stats_benchmarks`; S12 |
| H: DGPs, tolerances, required versus stress, authority | `calibration.py` | raw rows, tables, status |
| I: bound records, separated statuses, no live authority | `diagnostics.py` | `test_stats_diagnostics`; S13–S15 |
| Isolation (no MCP, provider or credential access) | `offline-run-fs.sh`, research lock | canary 28/28; methodology § Execution |
| No protected or holdout reads; no real-market optimization | synthetic DGPs; training-calendar counts only | code review; loader guard |

## Phase 2 handoff (not implemented)

Recommendations, in order:

1. **Fix return inference before any claim.** Predeclare a protocol 1C.3
   or 2.0 with fixed-b or pre-whitened HAC and a calibrated block rule,
   then recalibrate on the same DGPs plus combined stress. Until it
   passes, statistical records will keep returning `calibration_failure`
   by design.
2. **Extend calibration** to dependent-return DSR (for example a HAC
   Sharpe variance inside PSR), multi-asset cross-sectional DGPs, and
   realistic cost and turnover regimes.
3. **Declare research families** in experiment metadata before any new
   optimization. Retrofit families to past searches only as
   "undeclared", never retroactively.
4. **Treat the training span as underpowered** for daily strategies.
   Either target effects above the MDE, lengthen the authorized span
   under governance, or accept descriptive-only status.
5. **Benchmark library and factor set** (Phase 2 scope).
6. **External validation stays disabled.** Any future holdout protocol
   needs its own custody design, one-shot use and independent approval.

## Boundaries respected

- Synthetic data only, plus training-calendar counts that read no
  observations.
- No protected-window or holdout reads.
- No broker credentials or orders.
- No real-market optimization.
- No deployment, merge or push.
- No historical evidence altered: the Phase 1B diagnostics and records
  are unchanged.
