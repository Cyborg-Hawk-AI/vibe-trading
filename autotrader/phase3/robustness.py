"""Phase 3 S6 robustness (PHASE_3_ALPHA_DISCOVERY_SPEC.md section 8). numpy only; no data access."""
from __future__ import annotations

import math

import numpy as np


def _series(x) -> np.ndarray:
    a = np.asarray(x, dtype=float)
    if a.ndim != 1 or len(a) < 20 or not np.isfinite(a).all():
        raise ValueError("need a finite 1-D series of at least 20 observations; missing values are not imputed")
    return a


def max_drawdown(returns) -> float:
    """Largest peak-to-trough loss of the compounded equity curve, as a positive fraction."""
    equity = np.cumprod(1.0 + np.asarray(returns, dtype=float))
    peak = np.maximum.accumulate(np.concatenate(([1.0], equity)))[1:]
    return float(np.max(1.0 - equity / peak))


def stationary_bootstrap_indices(n: int, mean_block: float, rng: np.random.Generator) -> np.ndarray:
    """Politis-Romano stationary bootstrap: geometric block lengths, circular wrap."""
    p = 1.0 / mean_block
    idx = np.empty(n, dtype=np.int64)
    idx[0] = rng.integers(n)
    restart = rng.random(n) < p
    starts = rng.integers(n, size=n)
    for t in range(1, n):
        idx[t] = starts[t] if restart[t] else (idx[t - 1] + 1) % n
    return idx


def monte_carlo(returns, *, resamples: int, seed: int, periods_per_year: float, dd_limit: float = 0.25,
                mean_block: float | None = None) -> dict:
    r = _series(returns)
    n = len(r)
    block = mean_block or math.ceil(n ** (1 / 3))
    rng = np.random.default_rng(seed)
    sharpe, dd = np.empty(resamples), np.empty(resamples)
    for i in range(resamples):
        s = r[stationary_bootstrap_indices(n, block, rng)]
        sd = s.std(ddof=1)
        sharpe[i] = s.mean() / sd * math.sqrt(periods_per_year) if sd > 0 else 0.0
        dd[i] = max_drawdown(s)
    return {"method": "stationary_bootstrap", "resamples": resamples, "seed": seed, "mean_block": block,
            "sharpe_p05": float(np.quantile(sharpe, .05)), "sharpe_p50": float(np.median(sharpe)),
            "sharpe_p95": float(np.quantile(sharpe, .95)), "p_sharpe_le_0": float(np.mean(sharpe <= 0)),
            "dd_limit": dd_limit, "p_drawdown_gt_limit": float(np.mean(dd > dd_limit))}


def parameter_stability(scores: dict[tuple, float], selected: tuple) -> dict:
    """Neighbours differ by one grid step in exactly one dimension of a registered integer-indexed grid."""
    if selected not in scores:
        raise ValueError("selected configuration is not in the registered grid")
    base = scores[selected]
    neighbours = [scores[k] for k in scores
                  if sum(abs(a - b) for a, b in zip(k, selected)) == 1 and len(k) == len(selected)]
    if not neighbours or base == 0:
        return {"neighbours": len(neighbours), "retention": None, "sign_share": None}
    return {"neighbours": len(neighbours), "selected": base,
            "retention": float(np.median(neighbours) / base),
            "sign_share": float(np.mean(np.sign(neighbours) == np.sign(base)))}


def ex_ante_vol_regimes(market_returns, *, window: int = 63, n_regimes: int = 3, min_history: int = 252) -> np.ndarray:
    """Regime label at t from trailing volatility over t-window..t-1, cut at quantiles of the volatilities observed
    up to t-1 only (no look-ahead). -1 where history is insufficient."""
    m = _series(market_returns)
    labels = np.full(len(m), -1, dtype=int)
    vols = np.full(len(m), np.nan)
    for t in range(window, len(m)):
        vols[t] = m[t - window:t].std(ddof=1)
    for t in range(min_history, len(m)):
        past = vols[window:t]
        cuts = np.quantile(past, np.arange(1, n_regimes) / n_regimes)
        labels[t] = int(np.searchsorted(cuts, vols[t], side="right"))
    return labels


def regime_performance(returns, labels) -> dict:
    r, lab = _series(returns), np.asarray(labels)
    if lab.shape != r.shape:
        raise ValueError("labels must align with returns")
    out = {}
    for g in sorted(set(lab[lab >= 0].tolist())):
        x = r[lab == g]
        t = x.mean() / (x.std(ddof=1) / math.sqrt(len(x))) if len(x) > 2 and x.std(ddof=1) > 0 else float("nan")
        out[int(g)] = {"n": int(len(x)), "mean": float(x.mean()), "t": float(t)}
    means = [v["mean"] for v in out.values()]
    return {"regimes": out, "positive_share": float(np.mean(np.array(means) > 0)) if means else None,
            "worst_t": float(min(v["t"] for v in out.values())) if out else None}
