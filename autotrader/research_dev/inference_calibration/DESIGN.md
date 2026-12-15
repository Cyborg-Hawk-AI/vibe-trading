# IC-1: inference calibration study (pre-declared; synthetic data only)

**Purpose:** decide which inference procedures may be used for Phase 3 alpha and mean tests, and under what conditions. This responds to Codex's finding that EWC over-rejects under strong positive dependence (AR .85: 8.13% size; AR .95: 16.58%). That finding is independently reproduced; all integer counts are identical.

**Status:** this file, `design.py` and `core.py` are committed and published before any IC-1 cell is simulated. The design digest is printed by `design.digest()` and stored in every cell file.

## Design

### Estimand
The OLS intercept (Jensen alpha) of a strategy series on one benchmark. The null has true alpha = 0 and beta = 1, with benchmark drift. The mean-return test is the special case with a zero benchmark.

### Data-generating processes
There are 18, each run at n = 252, 637 and 1,095:
- iid;
- AR(1) innovations with ρ = .3, .6, .85, .95, .99, −.3, −.6;
- GARCH(1,1) with Gaussian and with t5 innovations;
- t3;
- overlapping 5-day and 20-day returns;
- stale prices (30% unobserved, catch-up on observation);
- irregular 1–3-day intervals;
- a variance break;
- Markov volatility regimes;
- a beta break.

### Estimators
There are 12:
- OLS_IID;
- NW_N (Bartlett with lag n^¼);
- NW_A (Andrews AR(1) plug-in);
- PW_NW (AR(1)-prewhitened Andrews);
- EWC_T (ν = 0.4·n^⅔, the current default);
- EWC_Q12 (ν = 12);
- CBB (circular block bootstrap of the mean, AR(1) block rule, B = 399);
- SUBSAMPLE (b = ⌈n^⅔⌉);
- four gated variants that refuse when the lag-1 autocorrelation of the alpha influence series exceeds .5 or .7.

### Metrics
Each cell uses 10,000 replications. The metrics are:
- one-sided 5% size;
- two-sided 95% coverage;
- power against a known alpha equal to 2.5 × the Monte Carlo sd of α̂ in the cell;
- rejections under a negative alpha;
- refusals;
- bias and its Monte Carlo standard error;
- 99% Clopper–Pearson intervals.

### Verdicts and selection
The verdict rule and the selection rule are given verbatim in `design.py`. Selection uses only synthetic cells and is fixed before results are seen.
