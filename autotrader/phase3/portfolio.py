"""Portfolio-level research primitives (strategy returns in, diagnostics/weights out). No market data here.

All weights for out-of-sample evaluation are estimated from rows strictly before the evaluation row.
Every weighting scheme evaluated counts as one trial in the family's multiplicity budget (WEIGHTING_SCHEMES).
"""
from __future__ import annotations

import numpy as np

WEIGHTING_SCHEMES = ("equal", "inverse_vol", "risk_parity_diag", "min_variance_shrunk")


def correlations(R: np.ndarray, factor: np.ndarray | None = None) -> dict:
    """R: T x K strategy returns. Raw and residual (after regressing each on the factor) correlation matrices."""
    raw = np.corrcoef(R.T)
    if factor is None:
        return {"raw": raw}
    X = np.column_stack([np.ones(len(factor)), factor])
    beta = np.linalg.lstsq(X, R, rcond=None)[0]
    resid = R - X @ beta
    return {"raw": raw, "residual": np.corrcoef(resid.T), "betas": beta[1]}


def redundancy(R: np.ndarray, threshold: float = .7) -> list[tuple[int, int, float]]:
    C = np.corrcoef(R.T)
    K = C.shape[0]
    return [(i, j, float(C[i, j])) for i in range(K) for j in range(i + 1, K) if abs(C[i, j]) >= threshold]


def risk_contributions(w: np.ndarray, cov: np.ndarray) -> dict:
    """Marginal and total contributions to portfolio volatility (Euler: contributions sum to portfolio vol)."""
    vol = float(np.sqrt(w @ cov @ w))
    mcr = cov @ w / vol
    return {"vol": vol, "marginal": mcr, "contribution": w * mcr, "share": w * mcr / vol}


def alpha_contributions(w: np.ndarray, alphas: np.ndarray) -> np.ndarray:
    """Marginal contribution of each strategy to portfolio alpha (alpha is linear in weights)."""
    return w * alphas


def weights(scheme: str, train: np.ndarray, shrink: float = .5) -> np.ndarray:
    K = train.shape[1]
    if scheme == "equal":
        return np.full(K, 1 / K)
    vol = train.std(0, ddof=1)
    if scheme == "inverse_vol":
        w = 1 / vol
    elif scheme == "risk_parity_diag":
        w = 1 / vol                               # equal risk under zero correlation (declared simplification)
    elif scheme == "min_variance_shrunk":
        S = np.cov(train.T)
        S = (1 - shrink) * S + shrink * np.diag(np.diag(S))
        w = np.linalg.solve(S, np.ones(K))
        w = np.clip(w, 0, None)                   # long-only allocation to strategies
        if w.sum() == 0:
            w = np.ones(K)
    else:
        raise ValueError(scheme)
    return w / w.sum()


def walk_forward(R: np.ndarray, scheme: str, train: int, rebalance: int, cost_per_turnover: float = 0.0,
                 band: float = 0.0) -> dict:
    """Out-of-sample portfolio returns; weights at row t use rows < t only. `band`: no trade if max |dw| < band."""
    T, K = R.shape
    w = np.full(K, 1 / K)
    out, turn, held = np.full(T, np.nan), np.zeros(T), False
    for t in range(train, T):
        if (t - train) % rebalance == 0:
            target = weights(scheme, R[t - train:t])
            dw = np.abs(target - w).sum() if held else np.abs(target).sum()
            if not held or np.abs(target - w).max() >= band:
                turn[t] = dw
                w = target
            held = True
        out[t] = float(R[t] @ w) - turn[t] * cost_per_turnover
        w = w * (1 + R[t])
        w = w / w.sum()
    return {"returns": out, "turnover": turn}


def vol_target(r: np.ndarray, target_annual: float, window: int, periods: int = 252, cap: float = 1.0) -> np.ndarray:
    """Scale exposure at t by target / trailing vol over rows < t (no look-ahead); exposure capped at `cap`."""
    out = np.full(len(r), np.nan)
    for t in range(window, len(r)):
        s = r[t - window:t].std(ddof=1) * np.sqrt(periods)
        out[t] = r[t] * (min(cap, target_annual / s) if s > 0 else 0.0)
    return out


def drawdown_control(r: np.ndarray, limit: float, cooloff: int) -> np.ndarray:
    """Go flat for `cooloff` rows after the running drawdown (through row t-1) exceeds `limit`."""
    out, eq, peak, off = np.zeros(len(r)), 1.0, 1.0, 0
    for t in range(len(r)):
        if off > 0:
            off -= 1
            continue
        out[t] = r[t]
        eq *= 1 + r[t]
        peak = max(peak, eq)
        if eq / peak - 1 < -limit:
            off, peak = cooloff, eq
    return out
