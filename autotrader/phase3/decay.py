"""Phase 3 alpha decay and half-life (spec section 8). numpy only."""
from __future__ import annotations

import math

import numpy as np


def _rank(a: np.ndarray) -> np.ndarray:
    order = a.argsort(kind="mergesort")
    r = np.empty(len(a))
    r[order] = np.arange(len(a))
    return r


def ic_by_horizon(signal, returns, horizons) -> dict[int, float]:
    """Mean cross-sectional Spearman IC between signal[t] and the single-period return at t+h (h >= 1).
    signal and returns are T x N, aligned so returns[t] is realised after signal[t] is known.
    Rows or cells with missing values are dropped, never imputed."""
    s, r = np.asarray(signal, float), np.asarray(returns, float)
    if s.shape != r.shape or s.ndim != 2:
        raise ValueError("signal and returns must be aligned T x N arrays")
    out = {}
    for h in horizons:
        if h < 1:
            raise ValueError("horizons start at 1: same-period correlation is look-ahead")
        ics = []
        for t in range(s.shape[0] - h):
            ok = np.isfinite(s[t]) & np.isfinite(r[t + h])
            if ok.sum() >= 10:
                a, b = _rank(s[t][ok]), _rank(r[t + h][ok])
                if a.std() > 0 and b.std() > 0:
                    ics.append(np.corrcoef(a, b)[0, 1])
        out[int(h)] = float(np.mean(ics)) if ics else float("nan")
    return out


def half_life(ic: dict[int, float]) -> dict:
    """Exponential fit IC(h) = IC(1) * exp(-lambda (h-1)) on positive ICs; half-life = ln 2 / lambda (periods)."""
    hs = np.array([h for h, v in ic.items() if np.isfinite(v) and v > 0], float)
    vs = np.array([ic[int(h)] for h in hs])
    if len(hs) < 3 or ic.get(1, float("nan")) <= 0:
        return {"half_life": None, "reason": "fewer than three positive ICs or non-positive IC at h=1"}
    slope = np.polyfit(hs - 1, np.log(vs), 1)[0]
    if slope >= 0:
        return {"half_life": math.inf, "lambda": float(-slope), "reason": "no measurable decay over the horizons"}
    return {"half_life": float(math.log(2) / -slope), "lambda": float(-slope)}


def performance_trend(returns, *, window: int) -> dict:
    """OLS slope of non-overlapping window means on time; t-statistic for decay (negative slope)."""
    r = np.asarray(returns, float)
    k = len(r) // window
    if k < 4:
        return {"windows": k, "slope": None, "t": None}
    m = r[:k * window].reshape(k, window).mean(axis=1)
    x = np.arange(k, dtype=float)
    beta, alpha = np.polyfit(x, m, 1)
    resid = m - (alpha + beta * x)
    se = math.sqrt(resid.var(ddof=2) / ((x - x.mean()) ** 2).sum())
    return {"windows": k, "slope": float(beta), "t": float(beta / se) if se > 0 else float("nan")}
