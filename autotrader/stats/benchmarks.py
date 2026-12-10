"""Workstream G: minimal benchmarks, research controls and factor attribution.

All benchmarks share the candidate's scored timestamps, eligible instruments, initial
capital and cost convention: weights decided at t earn asset returns at t + 1, and each
unit of turnover costs ``cost_rate``. This is an extensible interface, not the Phase 2
model library.
"""

from __future__ import annotations

import math
from typing import Callable

import numpy as np

from autotrader.stats.returns import ReturnSeries, StatisticalRefusal, long_run_variance


def _check(asset_returns) -> np.ndarray:
    a = np.asarray(asset_returns, dtype=float)
    if a.ndim != 2 or a.shape[0] < 3 or not a.shape[1] or not np.isfinite(a).all() or np.any(a <= -1):
        raise StatisticalRefusal("unavailable", "Benchmarks need an aligned finite T x K asset return matrix")
    return a


def portfolio_returns(weights, asset_returns, cost_rate: float) -> np.ndarray:
    """Causal accounting: weights[t] earn asset_returns[t + 1]; turnover cost at the rebalance."""
    w, a = np.asarray(weights, dtype=float), _check(asset_returns)
    if w.shape != a.shape or not np.isfinite(w).all() or not np.isfinite(cost_rate) or cost_rate < 0:
        raise StatisticalRefusal("unavailable", "Weights and asset returns are not aligned")
    gross = np.r_[0.0, np.sum(w[:-1] * a[1:], axis=1)]
    turnover = np.abs(np.diff(np.vstack([np.zeros(w.shape[1]), w]), axis=0)).sum(axis=1)
    returns = gross - cost_rate * np.r_[0.0, turnover[:-1]]
    if np.any(returns <= -1) or not np.isfinite(returns).all():
        raise StatisticalRefusal("assumption_violation", "Invalid or insolvent benchmark wealth")
    return returns


def cash(asset_returns, cost_rate: float = 0.0) -> np.ndarray:
    return np.zeros(_check(asset_returns).shape[0])


def buy_and_hold(asset_returns, cost_rate: float = 0.0) -> np.ndarray:
    """Equal initial allocation at t=0, then weights drift with prices; one entry cost."""
    a = _check(asset_returns)
    k = a.shape[1]
    values = np.vstack([np.full(k, 1.0 / k), (1.0 / k) * np.cumprod(1 + a[1:], axis=0)])
    total = values.sum(axis=1)
    out = np.r_[0.0, total[1:] / total[:-1] - 1.0]
    out[1] -= cost_rate  # one unit of entry turnover at t=0, paid in the t=1 return (shared convention)
    return out


def _trailing(a: np.ndarray, lookback: int) -> np.ndarray:
    """Cumulative return over t-lookback+1..t, known at the close of t (NaN during warmup)."""
    growth = np.cumprod(1 + a, axis=0)
    out = np.full(a.shape, np.nan)
    out[lookback:] = growth[lookback:] / growth[:-lookback] - 1
    return out


def momentum(asset_returns, cost_rate: float = 0.0, *, lookback: int = 20, long_only: bool = True) -> np.ndarray:
    a = _check(asset_returns)
    signal = np.nan_to_num(np.sign(_trailing(a, lookback)))
    if long_only:
        signal = np.maximum(signal, 0.0)
    weights = signal / a.shape[1]
    return portfolio_returns(weights, a, cost_rate)


def mean_reversion(asset_returns, cost_rate: float = 0.0, *, lookback: int = 5, long_only: bool = True) -> np.ndarray:
    a = _check(asset_returns)
    signal = np.nan_to_num(-np.sign(_trailing(a, lookback)))
    if long_only:
        signal = np.maximum(signal, 0.0)
    return portfolio_returns(signal / a.shape[1], a, cost_rate)


def randomized_exposure(candidate_weights, asset_returns, cost_rate: float, *, controls: int, seed: int,
                        min_shift: int = 5) -> np.ndarray:
    """Descriptive shifts preserve weight histograms but alter regime alignment and boundary turnover."""
    w, a = np.asarray(candidate_weights, dtype=float), _check(asset_returns)
    n = len(w)
    if type(controls) is not int or controls < 1 or type(min_shift) is not int or min_shift < 1:
        raise StatisticalRefusal("unavailable", "Invalid exposure control configuration")
    if n < 4 * min_shift:
        raise StatisticalRefusal("insufficient_evidence", "Series too short for exposure controls")
    rng = np.random.default_rng(seed)
    return np.stack([portfolio_returns(np.roll(w, int(k), axis=0), a, cost_rate)
                     for k in rng.integers(min_shift, n - min_shift + 1, size=controls)])


BENCHMARKS: dict[str, Callable] = {
    "cash": cash, "buy_and_hold": buy_and_hold, "momentum": momentum, "mean_reversion": mean_reversion,
}


def benchmark_suite(asset_returns, cost_rate: float, *, names=None) -> dict[str, np.ndarray]:
    return {name: BENCHMARKS[name](asset_returns, cost_rate) for name in (names or BENCHMARKS)}


def factor_attribution(returns, factors, *, bandwidth: int | None = None) -> dict:
    """OLS r = alpha + B f + e with Newey–West HAC standard errors; separates exposure from alpha."""
    r = np.asarray(returns, dtype=float)
    f = np.asarray(factors, dtype=float)
    f = f[:, None] if f.ndim == 1 else f
    if r.ndim != 1 or f.ndim != 2 or len(r) != len(f) or len(r) < f.shape[1] + 10 or not (np.isfinite(r).all() and np.isfinite(f).all()):
        raise StatisticalRefusal("unavailable", "Returns and factors must be aligned, finite and long enough")
    x = np.column_stack([np.ones(len(r)), f])
    q, upper = np.linalg.qr(x)
    if np.linalg.matrix_rank(upper) != upper.shape[0]:
        raise StatisticalRefusal("unavailable", "Rank-deficient factor attribution")
    inverse = np.linalg.solve(upper, np.eye(len(upper)))
    xtx_inv = inverse @ inverse.T
    beta = inverse @ q.T @ r
    resid = r - x @ beta
    scores = x * resid[:, None]
    n = len(r)
    lag = int(math.floor(4 * (n / 100) ** (2 / 9))) if bandwidth is None else bandwidth
    if type(lag) is not int or not 0 <= lag < n:
        raise StatisticalRefusal("unavailable", "Invalid attribution bandwidth")
    meat = scores.T @ scores / n
    for k in range(1, lag + 1):
        g = scores[k:].T @ scores[:-k] / n
        meat += (1 - k / (lag + 1)) * (g + g.T)
    cov = n * xtx_inv @ meat @ xtx_inv
    se = np.sqrt(np.diag(cov))
    if not np.isfinite(se).all() or np.any(se <= 0):
        raise StatisticalRefusal("unavailable", "Undefined HAC attribution scale")
    return {"evidence_class": "diagnostic_only", "alpha": float(beta[0]), "alpha_se": float(se[0]), "alpha_t": float(beta[0] / se[0]),
            "betas": beta[1:].tolist(), "beta_se": se[1:].tolist(), "bandwidth": lag,
            "residual_long_run_variance": long_run_variance(resid, lag),
            "explained_by_exposure": float(np.mean(x[:, 1:] @ beta[1:]))}


def aligned_benchmark_returns(candidate: ReturnSeries, benchmark: ReturnSeries) -> np.ndarray:
    """Check scored timing and capital for a descriptive comparison."""
    if (not isinstance(benchmark, ReturnSeries) or candidate.opening_timestamp is None
            or candidate.opening_timestamp != benchmark.opening_timestamp
            or not candidate.timestamps.equals(benchmark.timestamps)
            or candidate.initial_capital != benchmark.initial_capital):
        raise StatisticalRefusal("unavailable", "Benchmark must share scored timing and opening capital")
    return benchmark.returns
