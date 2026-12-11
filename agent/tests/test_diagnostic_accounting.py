"""Exact accounting checks for corrected diagnostic kernels (Workstream C)."""

import math
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from backtest.diagnostic_schema import QUARANTINE, verify_record
from backtest.validation import (
    _path_metrics, bootstrap_sharpe_ci, conventional_returns, run_validation, walk_forward_analysis,
)


def test_first_losing_trade_is_a_drawdown_from_initial_capital():
    metrics = _path_metrics(np.array([-10., 0., 0.]), 100.)
    assert metrics["max_dd"] == pytest.approx(-0.10, abs=1e-12)
    assert _path_metrics(np.array([5., -10.5]), 100.)["max_dd"] == pytest.approx(-0.10, abs=1e-12)


def test_per_trade_ratio_is_not_annualized():
    pnls = np.array([1., -0.5, 2., 0.25])
    equity = np.r_[100., 100. + np.cumsum(pnls)]
    returns = np.diff(equity) / equity[:-1]
    assert _path_metrics(pnls, 100.)["sharpe"] == pytest.approx(returns.mean() / (returns.std() + 1e-10))


def test_conventional_returns_retain_initial_loss():
    equity = pd.Series([90., 91., 92., 93., 94., 95.], index=pd.date_range("2024-01-01", periods=6))
    returns = conventional_returns(equity, 100.)
    assert returns[0] == pytest.approx(-0.10)
    assert len(returns) == 6
    assert np.prod(1 + returns) - 1 == pytest.approx(-0.05)
    assert len(conventional_returns(equity)) == 5  # without capital, the first mark is the base


def test_bootstrap_kernel_sees_initial_loss():
    equity = pd.Series([90., 91., 92., 93., 94., 95.], index=pd.date_range("2024-01-01", periods=6))
    with_capital = bootstrap_sharpe_ci(equity, n_bootstrap=20, initial_capital=100.)
    without = bootstrap_sharpe_ci(equity, n_bootstrap=20)
    assert with_capital["observed_sharpe"] < without["observed_sharpe"]
    assert with_capital["inference"] == QUARANTINE["bootstrap"]


@pytest.mark.parametrize("n_windows", [1, 2, 3, 4, 5])
def test_segments_compound_to_total_return_including_boundary_losses(n_windows):
    marks = [95., 96., 97., 80., 81., 82., 70., 71., 72., 73., 60., 61., 62., 63., 64.]
    equity = pd.Series(marks, index=pd.date_range("2024-01-01", periods=len(marks)))
    result = walk_forward_analysis(equity, [], n_windows=n_windows, initial_capital=100.)
    returns = [window["return"] for window in result["windows"]]
    assert math.prod(1 + r for r in returns) - 1 == pytest.approx(marks[-1] / 100. - 1, abs=1e-12)
    assert result["total_return"] == pytest.approx(result["compounded_return"], abs=1e-12)
    assert result["segmentation"] == "fixed_replay_segments_no_retraining"
    ends = [window["end"] for window in result["windows"]]
    starts = [window["start"] for window in result["windows"]]
    assert starts[1:] == ends[:-1]  # boundary returns are attributed, never dropped


def test_boundary_gap_loss_is_counted():
    # 100 -> 100 -> 50 crash sits exactly on the window boundary.
    equity = pd.Series([100., 100., 50., 50.], index=pd.date_range("2024-01-01", periods=4))
    result = walk_forward_analysis(equity, [], n_windows=2)
    assert [w["return"] for w in result["windows"]] == pytest.approx([0.0, -0.5])
    assert result["total_return"] == pytest.approx(-0.5)


def test_segment_trades_are_not_double_counted_at_shared_boundary():
    index = pd.date_range("2024-01-01", periods=8)
    equity = pd.Series(np.linspace(100, 110, 8), index=index)
    trades = [SimpleNamespace(pnl=1., entry_time=ts) for ts in index]
    result = walk_forward_analysis(equity, trades, n_windows=3, initial_capital=100.)
    assert sum(window["trades"] for window in result["windows"]) == len(trades)


def test_run_validation_quarantines_invalid_inference_and_reconciles_segments():
    marks = [90., 91., 89., 93., 92., 95., 94., 97., 96., 99.]
    equity = pd.Series(marks, index=pd.date_range("2024-01-01", periods=len(marks)))
    records = run_validation({"validation": {"monte_carlo": {}, "bootstrap": {}, "walk_forward": {"n_windows": 3}}},
                             equity, [], 100.)
    for method in ("monte_carlo", "bootstrap"):
        assert records[method]["status"] == "quarantined"
        assert records[method]["metrics"] is None
        assert records[method]["inference"] == "invalid_quarantined"
    segments = records["walk_forward"]
    assert segments["status"] == "completed" and segments["inference"] == "descriptive_only"
    assert segments["metrics"]["total_return"] == pytest.approx(-0.01)  # 100 -> 99, not 90 -> 99
    verify_record(segments, "walk_forward")
