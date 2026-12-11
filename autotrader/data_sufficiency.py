"""Diagnostic information accounting for an independently declared scored grid."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from autotrader.stats.returns import long_run_variance, sharpe_influence


def coverage_diagnostic(grid, marks: pd.Series, *, warmup: int, bandwidths: tuple[int, ...]) -> dict:
    """Never impute, collapse gaps, or interpret empirical LRV as qualification."""
    expected = pd.DatetimeIndex(grid)
    index = marks.index
    if (not isinstance(index, pd.DatetimeIndex) or expected.tz is None or index.tz is None
            or expected.hasnans or index.hasnans or not expected.is_unique or not index.is_unique
            or not expected.is_monotonic_increasing or not index.is_monotonic_increasing
            or not index.isin(expected).all() or type(warmup) is not int or not 0 <= warmup < len(expected)):
        raise ValueError("Invalid expected grid, warm-up or observed index")
    if len(set(bandwidths)) != len(bandwidths) or any(type(lag) is not int or lag < 0 for lag in bandwidths):
        raise ValueError("Require unique nonnegative bandwidths")
    values = marks.to_numpy(dtype=float)
    usable = index[np.isfinite(values)]
    scored = expected[warmup:]
    report = {"expected": len(expected), "observed": len(index), "usable": len(usable),
              "warmup": warmup, "expected_scored": len(scored),
              "usable_scored": int(scored.isin(usable).sum()), "complete": expected.isin(usable).all().item(),
              "qualification": "diagnostic_only", "sensitivity": {}}
    if not report["complete"] or len(scored) < 3:
        return report
    r = marks.reindex(scored).to_numpy(dtype=float)
    if np.var(r) <= 0 or any(lag >= len(r) for lag in bandwidths):
        raise ValueError("Degenerate sample or unsupported bandwidth")
    for name, influence in (("mean", r), ("volatility_proxy", (r-r.mean())**2),
                            ("sharpe", sharpe_influence(r))):
        variance = np.var(influence)
        scenarios = {}
        for lag in bandwidths:
            lrv = long_run_variance(influence, lag)
            if math.isfinite(lrv) and lrv > 0 and variance > 0:
                scenarios[str(lag)] = {"lrv": lrv, "effective_n": float(len(r)*variance/lrv)}
        report["sensitivity"][name] = scenarios
    return report
