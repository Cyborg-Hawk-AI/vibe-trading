"""Data-free adapters between 1C.4 development methods and the Phase 2A interface contracts.

Nothing here reads data. Callers pass arrays they obtained from a registered class C snapshot
(``PHASE_2A_DATA_INTERFACES.md``); the adapters only enforce the contract's conventions:

* the pre-2024 historical development boundary (refuse any timestamp on/after 2024-01-01);
* returns come from ``autotrader.stats.returns.ReturnSeries`` (net of fees/financing, first
  return from initial capital) — the frozen canonical return definition;
* factor columns from the shared historical tree are in **percent** and become decimals;
* strategy and factor periods must carry identical timestamps (same scored grid);
* ``FF3_MKT_RF`` and ``FF5_MKT_RF`` are one market series and may not both enter a model;
* French factors carry ``availability_verified = false``: alpha estimates on them are
  development diagnostics only.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from autotrader.research_dev.phase1c4.alpha import AlphaRefusal, factor_alpha
from autotrader.research_dev.phase1c4.methods import evaluate, outcomes  # noqa: F401  (re-exported)

DEVELOPMENT_BOUNDARY = pd.Timestamp("2024-01-01", tz="UTC")
DUPLICATE_SERIES = ({"FF3_MKT_RF", "FF5_MKT_RF"},)


def require_development_window(timestamps) -> pd.DatetimeIndex:
    ts = pd.DatetimeIndex(timestamps)
    ts = ts.tz_localize("UTC") if ts.tz is None else ts.tz_convert("UTC")
    if len(ts) and ts.max() >= DEVELOPMENT_BOUNDARY:
        raise PermissionError("Observation on/after 2024-01-01: outside the historical development boundary")
    return ts


def excess_returns(series, rf_per_period: np.ndarray) -> np.ndarray:
    """Net excess returns of a frozen ``ReturnSeries`` on its own scored grid."""
    require_development_window(series.timestamps)
    r = series.returns
    rf = np.asarray(rf_per_period, dtype=float)
    if rf.shape != r.shape or not np.isfinite(rf).all():
        raise AlphaRefusal("Risk-free series must be finite and aligned to the scored grid")
    return r - rf


def factor_matrix(frame: pd.DataFrame, columns: list[str], timestamps) -> np.ndarray:
    """Decimal factor returns for ``columns`` on exactly ``timestamps`` (percent -> decimal)."""
    for dup in DUPLICATE_SERIES:
        if len(dup & set(columns)) > 1:
            raise AlphaRefusal(f"{sorted(dup)} are the same series and cannot both be factors")
    ts = require_development_window(timestamps)
    idx = require_development_window(frame.index)
    if not idx.equals(ts):
        raise AlphaRefusal("Factor dates differ from the strategy's scored grid")
    values = frame[columns].to_numpy(dtype=float) / 100.0
    if not np.isfinite(values).all():
        raise AlphaRefusal("Missing or non-finite factor value on the scored grid")
    return values


def development_alpha(series, rf_per_period, factor_frame, columns, rule="ewc") -> dict:
    y = excess_returns(series, rf_per_period)
    f = factor_matrix(factor_frame, columns, series.timestamps)
    out = factor_alpha(y, f, rule=rule)
    out["evidence_class"] = "diagnostic_only"
    return out
