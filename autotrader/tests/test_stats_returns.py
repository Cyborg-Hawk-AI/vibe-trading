"""Workstream A: hand-computed and property checks for return estimands."""

import math

import numpy as np
import pandas as pd
import pytest

from autotrader.stats import returns as R


def _series(equity, capital=100.0, freq="D"):
    stamps = pd.date_range("2024-01-02", periods=len(equity), freq=freq, tz="UTC")
    return R.ReturnSeries(capital, np.array(equity, dtype=float), stamps,
                          opening_timestamp=stamps[0] - pd.Timedelta(days=1))


def test_initial_scored_return_is_retained():
    series = _series([90, 91, 92, 93, 94, 95])
    assert series.returns[0] == pytest.approx(-0.10)
    assert np.prod(1 + series.returns) - 1 == pytest.approx(-0.05)


def test_drawdown_starts_from_initial_capital():
    assert R.max_drawdown(100, [90, 90, 90]) == pytest.approx(0.10)
    assert R.max_drawdown(100, [110, 99, 120]) == pytest.approx(0.10)


def test_periods_per_year_follow_calendar_not_bar_count():
    daily = pd.date_range("2024-01-01", periods=366, freq="D", tz="UTC")  # 365 intervals in 365 days
    assert R.periods_per_year(daily) == pytest.approx(365.25)
    business = pd.bdate_range("2024-01-01", "2024-12-31", tz="UTC")
    assert 250 < R.periods_per_year(business) < 263
    hourly = pd.date_range("2024-01-01", periods=25, freq="h", tz="UTC")
    assert R.periods_per_year(hourly) == pytest.approx(24 * 365.25)


def test_newey_west_hand_computed():
    assert R.long_run_variance([1, 2, 3, 4], 1) == pytest.approx(1.5625)
    assert R.long_run_variance([1, 2, 3, 4], 0) == pytest.approx(1.25)
    assert R.newey_west_bandwidth(100) == 4 and R.newey_west_bandwidth(1000) == 6


def test_sortino_hand_computed():
    r = np.array([0.02, -0.01, 0.03, -0.02])
    downside = math.sqrt((0.01 ** 2 + 0.02 ** 2) / 4)
    assert R.sortino(r, 0.0) == pytest.approx(np.mean(r) / downside)
    with pytest.raises(R.StatisticalRefusal):
        R.sortino(np.array([0.01, 0.02]), 0.0)


def test_iid_sharpe_standard_error_matches_mertens_for_gaussian():
    rng = np.random.default_rng(7)
    x = rng.normal(0.05, 1.0, 200_000)
    sr = np.mean(x) / np.std(x)
    assert R.sharpe_standard_error(x, dependent=False) ** 2 * len(x) == pytest.approx(1 + sr ** 2 / 2, rel=0.02)


def test_dependence_raises_long_run_variance_and_lowers_effective_n():
    rng = np.random.default_rng(11)
    e = rng.normal(size=5000)
    ar = np.empty_like(e)
    ar[0] = e[0]
    for t in range(1, len(e)):
        ar[t] = 0.5 * ar[t - 1] + e[t]
    assert R.effective_sample_size(ar) < 0.6 * len(ar)
    assert R.effective_sample_size(e) == pytest.approx(len(e), rel=0.15)


def test_annualized_arithmetic_and_compounded_growth_are_distinct():
    rng = np.random.default_rng(3)
    equity = 100 * np.cumprod(1 + rng.normal(0.0005, 0.02, 400))
    out = R.summarize(_series(equity, freq="B"))
    assert out["arithmetic_annual_return"] > out["realized_compounded_annual_growth"]
    assert out["sharpe_annual_iid_scaled"] == pytest.approx(out["sharpe"] * math.sqrt(out["periods_per_year"]))


@pytest.mark.parametrize("equity, status", [
    ([100, -1, 50], "assumption_violation"), ([100, float("nan")], "unavailable"),
])
def test_undefined_inputs_refuse(equity, status):
    with pytest.raises(R.StatisticalRefusal) as caught:
        _series(equity).returns
    assert caught.value.status == status


def test_check_series_refusals():
    with pytest.raises(R.StatisticalRefusal, match="insufficient_evidence"):
        R.check_series(np.ones(10) + np.arange(10))
    with pytest.raises(R.StatisticalRefusal, match="Zero variance"):
        R.check_series(np.zeros(100))
    with pytest.raises(R.StatisticalRefusal, match="non-finite"):
        R.check_series(np.r_[np.ones(99), np.inf])


def test_from_evidence_reconstructs_grid_capital_and_trades():
    grid = [["2024-01-01", "2024-01-01T14:30Z", "2024-01-01T21:00Z"]] + [
        [f"2024-01-0{d}", f"2024-01-0{d}T14:30Z", f"2024-01-0{d}T21:00Z"] for d in range(2, 6)]
    evidence = {
        "status": "completed", "cohort": {"lead_bars": 1}, "grid": grid, "initial_equity": 1000.0,
        "observations": [{"equity": e, "fees": 2.0, "financing": 0.0} for e in (990, 1010, 1005, 1020)],
        "events": [{"kind": "entry", "symbol": "S", "fee": 1.0}, {"kind": "exit", "symbol": "S", "fee": 1.0,
                                                                   "gross_pnl": 22.0}],
    }
    series = R.ReturnSeries.from_evidence(evidence)
    assert series.returns[0] == pytest.approx(-0.01)
    assert series.trade_net_pnl == (20.0,)
    assert R.summarize(series, benchmark=np.zeros(4))["benchmark_relative_mean"] == pytest.approx(
        np.mean(series.returns))
    with pytest.raises(R.StatisticalRefusal):
        R.ReturnSeries.from_evidence(dict(evidence, observations=evidence["observations"][:2]))
