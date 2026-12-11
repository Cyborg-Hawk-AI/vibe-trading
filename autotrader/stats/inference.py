"""Workstream B: dependence-aware hypothesis tests replacing quarantined inference.

Claims (positive return, benchmark outperformance, risk-adjusted performance,
predictive signal, economic viability) are distinct hypotheses with distinct
inputs. Trade-order permutation is never used.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import stats

from autotrader.stats.protocol import PROTOCOL
from autotrader.stats.returns import (
    StatisticalRefusal, autocorrelation, autocovariances, check_series, effective_sample_size,
    long_run_variance, newey_west_bandwidth, per_period_rate, sharpe_standard_error,
)

ALPHA = PROTOCOL["thresholds"]["alpha_one_sided"]
CLAIMS = tuple(PROTOCOL["hypotheses"])


def check_prerequisites(x) -> dict:
    """Refuse inference when weak-dependence prerequisites are materially violated."""
    pre = PROTOCOL["prerequisites"]
    x = check_series(x)
    rho = autocorrelation(x, 1)
    if abs(rho) > pre["max_abs_lag1_autocorrelation"]:
        raise StatisticalRefusal("assumption_violation", f"|lag-1 autocorrelation| {abs(rho):.3f} exceeds bound")
    n_eff = effective_sample_size(x)
    if n_eff < pre["min_effective_observations"]:
        raise StatisticalRefusal("insufficient_evidence", f"effective sample size {n_eff:.1f} too small")
    return {"n": len(x), "n_effective": n_eff, "lag1_autocorrelation": rho}


def hac_mean_test(x, delta: float = 0.0, *, bandwidth: int | None = None, confidence: float = 0.95) -> dict:
    """One-sided HAC t-test of H0: E[x] <= delta (Newey–West Bartlett, t(n-1) reference)."""
    facts = check_prerequisites(x)
    x = np.asarray(x, dtype=float)
    n = len(x)
    lag = newey_west_bandwidth(n) if bandwidth is None else int(bandwidth)
    lrv = long_run_variance(x, lag)
    if lrv <= 0:
        raise StatisticalRefusal("assumption_violation", "Non-positive long-run variance")
    se = math.sqrt(lrv / n)
    mean = float(np.mean(x))
    t_stat = (mean - delta) / se
    q = stats.t.ppf(0.5 + confidence / 2, n - 1)
    return dict(facts, method="hac_mean_t", estimate=mean, delta=delta, standard_error=se, statistic=t_stat,
                p_value=float(stats.t.sf(t_stat, n - 1)), ci=(mean - q * se, mean + q * se),
                one_sided_lower=mean - stats.t.ppf(1 - ALPHA, n - 1) * se, bandwidth=lag)


def politis_white_block_length(x) -> float:
    """Expected stationary-bootstrap block length (Politis & White 2004; Patton, Politis & White 2009)."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    k_n = max(5, int(math.ceil(math.sqrt(math.log10(n)))))
    m_max = int(math.ceil(math.sqrt(n))) + k_n
    b_max = math.ceil(min(3 * math.sqrt(n), n / 3))
    threshold = 2.0 * math.sqrt(math.log10(n) / n)
    rho = np.array([autocorrelation(x, k) for k in range(1, m_max + k_n + 1)])
    m_hat = None
    for m in range(1, m_max + 1):
        if np.all(np.abs(rho[m - 1:m - 1 + k_n]) < threshold):
            m_hat = m
            break
    if m_hat is None:
        m_hat = m_max
    big_m = min(2 * m_hat, m_max)
    gamma = autocovariances(x, big_m)
    lags = np.arange(-big_m, big_m + 1)
    t = np.abs(lags) / big_m if big_m else np.zeros(1)
    window = np.where(t <= 0.5, 1.0, np.where(t <= 1.0, 2.0 * (1.0 - t), 0.0))
    cov = gamma[np.abs(lags)]
    g_hat = float(np.sum(window * np.abs(lags) * cov))
    spectral = float(np.sum(window * cov))
    d_sb = 2.0 * spectral ** 2
    if d_sb <= 0 or g_hat == 0:
        return 1.0
    block = (2.0 * g_hat ** 2 / d_sb) ** (1.0 / 3.0) * n ** (1.0 / 3.0)
    return float(min(max(block, 1.0), b_max))


def stationary_bootstrap_indices(n: int, resamples: int, block: float, rng: np.random.Generator) -> np.ndarray:
    """Politis & Romano (1994) indices: geometric blocks with mean ``block``, circular wrap."""
    p = 1.0 / max(block, 1.0)
    starts = rng.integers(0, n, size=(resamples, n))
    new = rng.random((resamples, n)) < p
    new[:, 0] = True
    t = np.arange(n)
    start_time = np.maximum.accumulate(np.where(new, t, 0), axis=1)
    start_value = np.take_along_axis(starts, start_time, axis=1)
    return (start_value + t - start_time) % n


def bootstrap_mean_test(x, delta: float = 0.0, *, resamples: int | None = None, seed: int,
                        block: float | None = None, confidence: float = 0.95) -> dict:
    """Null-recentred stationary-bootstrap test of H0: E[x] <= delta, percentile CI."""
    facts = check_prerequisites(x)
    x = np.asarray(x, dtype=float)
    resamples = PROTOCOL["methods"]["stationary_bootstrap_mean"]["resamples"] if resamples is None else resamples
    block = politis_white_block_length(x) if block is None else float(block)
    rng = np.random.default_rng(seed)
    means = x[stationary_bootstrap_indices(len(x), resamples, block, rng)].mean(axis=1)
    mean = float(np.mean(x))
    exceed = int(np.sum(means - mean >= mean - delta))  # recentred null distribution
    lo, hi = np.quantile(means, [0.5 - confidence / 2, 0.5 + confidence / 2])
    return dict(facts, method="stationary_bootstrap_mean", estimate=mean, delta=delta,
                p_value=(1 + exceed) / (resamples + 1), ci=(float(lo), float(hi)), block_length=block,
                resamples=resamples, seed=seed, statistic=mean - delta)


def hac_sharpe_test(x, sharpe0: float = 0.0, *, bandwidth: int | None = None, confidence: float = 0.95) -> dict:
    """One-sided test of H0: SR <= sharpe0 (per period) using the HAC influence-function SE."""
    facts = check_prerequisites(x)
    x = np.asarray(x, dtype=float)
    estimate = float(np.mean(x) / np.std(x))
    se = sharpe_standard_error(x, bandwidth)
    z = (estimate - sharpe0) / se
    q = stats.norm.ppf(0.5 + confidence / 2)
    return dict(facts, method="hac_sharpe", estimate=estimate, sharpe0=sharpe0, standard_error=se, statistic=z,
                p_value=float(stats.norm.sf(z)), ci=(estimate - q * se, estimate + q * se),
                bandwidth=newey_west_bandwidth(len(x)) if bandwidth is None else bandwidth)


def signal_randomization_test(run_strategy, signal, *, min_shift: int, replications: int, seed: int) -> dict:
    """H0: signal timing is uninformative. Circularly shift the causal signal and rerun the strategy.

    ``run_strategy(signal) -> net period returns`` must execute causally with the same
    portfolio construction, costs and execution constraints as the candidate. Shifts keep
    the signal's own dependence and exposure profile and break alignment with returns.
    """
    signal = np.asarray(signal, dtype=float)
    n = len(signal)
    if min_shift < 1 or n < 4 * min_shift:
        raise StatisticalRefusal("insufficient_evidence", "Series too short for the minimum circular shift")
    observed = np.asarray(run_strategy(signal), dtype=float)
    check_series(observed)
    statistic = float(np.mean(observed))
    rng = np.random.default_rng(seed)
    shifts = rng.integers(min_shift, n - min_shift + 1, size=replications)
    null = np.array([np.mean(run_strategy(np.roll(signal, int(k)))) for k in shifts])
    if not np.isfinite(null).all():
        raise StatisticalRefusal("unavailable", "Non-finite rerun under the null")
    return {"method": "signal_circular_shift", "estimate": statistic, "statistic": statistic,
            "p_value": (1 + int(np.sum(null >= statistic))) / (replications + 1), "replications": replications,
            "min_shift": min_shift, "seed": seed, "n": n, "evidence_class": "diagnostic_only"}


def evaluate_claim(claim: str, *, returns, periods_per_year: float, benchmark=None, rf_annual: float | None = None,
               delta_annual: float | None = None, sharpe0_annual: float = 0.0, method: str = "hac") -> dict:
    """Run the predeclared test for one claim. Distinct claims are never substituted for one another."""
    if method not in {"hac", "bootstrap"} or (claim == "risk_adjusted" and method != "hac"):
        raise ValueError("Unsupported method for this estimand")
    if not math.isfinite(periods_per_year) or periods_per_year <= 0:
        raise ValueError("Invalid periods per year")
    if any(value is not None and not math.isfinite(value) for value in
           (delta_annual, sharpe0_annual, rf_annual)) or (rf_annual is not None and rf_annual <= -1):
        raise ValueError("Invalid claim threshold or rate")
    if claim not in CLAIMS or claim == "predictive_signal":
        raise ValueError("predictive_signal requires signal_randomization_test with a causal strategy rerun")
    rf_annual = PROTOCOL["conventions"]["rf_annual"] if rf_annual is None else rf_annual
    r = np.asarray(returns, dtype=float)
    base = {"claim": claim, "protocol": PROTOCOL["version"], "alpha": ALPHA}
    try:
        if claim in ("benchmark_outperformance", "economic_viability"):
            if benchmark is None:
                raise StatisticalRefusal("unavailable", "Benchmark returns are required for this claim")
            benchmark = np.asarray(benchmark, dtype=float)
            if r.ndim != 1 or benchmark.shape != r.shape or not np.isfinite(benchmark).all():
                raise StatisticalRefusal("unavailable", "Benchmark is not aligned to the scored returns")
            series = r - benchmark
        elif claim == "risk_adjusted":
            series = r - per_period_rate(rf_annual, periods_per_year)
        else:
            series = r
        if claim == "risk_adjusted":
            result = hac_sharpe_test(series, sharpe0_annual / math.sqrt(periods_per_year))
        else:
            if delta_annual is None:
                delta_annual = (PROTOCOL["thresholds"]["default_economic_delta_annual"]
                                if claim == "economic_viability" else 0.0)
            delta = delta_annual / periods_per_year
            result = (hac_mean_test(series, delta) if method == "hac"
                      else bootstrap_mean_test(series, delta, seed=PROTOCOL["calibration"]["seeds"]["base"]))
        return dict(base, **result, status="completed", significant=result["p_value"] <= ALPHA,
                    delta_annual=delta_annual)
    except StatisticalRefusal as refusal:
        return dict(base, status=refusal.status, reason=refusal.reason, significant=None)
