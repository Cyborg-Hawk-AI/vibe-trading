"""Quarantined heuristics confer no validation, promotion or live authority (Workstream C)."""

import numpy as np
import pandas as pd

from autotrader.config import PipelineConfig
from autotrader.simulator import (
    VALIDATION_METHODS, SimulationResult, _score_equity, incomplete_validation_methods,
)
from backtest.validation import run_validation

BINDING = {f"{name}_sha256": "a" * 64 for name in ("candidate", "cohort", "evidence", "runtime")}
BINDING["attempt_id"] = "b" * 32


def _steady_gain(periods, freq):
    index = pd.date_range("2024-01-02 09:30", periods=periods, freq=freq)
    return pd.Series(100_000 * np.cumprod(np.full(periods, 1.004)), index=index)


def test_overlapping_window_heuristic_never_sets_validation_pass():
    result = SimulationResult({}, "synthetic", "equities", True, partition="validation", interval="1D")
    result.trade_count = 200
    _score_equity(result, _steady_gain(400, "B"), PipelineConfig(), 0, None, 252)
    assert result.oos_pass_rate == 1.0  # the heuristic would have passed under v1
    assert result.gate_passed is False


def test_daytrade_session_heuristic_never_sets_validation_pass():
    result = SimulationResult({}, "synthetic", "equities", True, partition="validation", interval="5m")
    result.trade_count = 10_000
    _score_equity(result, _steady_gain(78 * 40, "5min"), PipelineConfig(), 0, None, 252 * 78)
    assert result.daytrade_gate_used is True
    assert result.gate_passed is False


def test_quarantined_methods_keep_advanced_validation_incomplete_even_when_genuine():
    equity = pd.Series([100., 100.7, 100.9, 100.4, 103., 100.2, 102., 102.3, 101.4] * 3,
                       index=pd.date_range("2024-02-01", periods=27))
    args = ({"validation": VALIDATION_METHODS}, equity, [], 100., 252)
    records = run_validation(*args, identity=BINDING)
    assert records["walk_forward"]["status"] == "completed"
    assert sorted(incomplete_validation_methods(records, replay_args=args, identity=BINDING)) == [
        "bootstrap", "monte_carlo"]
