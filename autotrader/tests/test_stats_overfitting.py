"""Workstream E: PSR/DSR reference values and CSCV PBO behavior."""

import math

import numpy as np
import pytest

from autotrader.stats import overfitting as O
from autotrader.stats.returns import StatisticalRefusal


def test_psr_hand_computed():
    expected = 0.5 * (1 + math.erf(0.1 * 10 / math.sqrt(1.005) / math.sqrt(2)))
    assert O.probabilistic_sharpe_ratio(0.1, 0.0, 101, 0.0, 3.0) == pytest.approx(expected)
    assert O.probabilistic_sharpe_ratio(0.1, 0.0, 101, -1.0, 9.0) < expected  # negative skew, fat tails


def test_expected_maximum_sharpe_reference():
    assert O.expected_maximum_sharpe(100, 1.0) == pytest.approx(2.5314, abs=2e-3)
    assert O.expected_maximum_sharpe(1, 1.0) == 0.0
    assert O.expected_maximum_sharpe(1000, 0.01) > O.expected_maximum_sharpe(10, 0.01)


def test_dsr_falls_with_trials_and_sensitivity_reports_each_assumption():
    rng = np.random.default_rng(0)
    trials = rng.normal(0, 1, (500, 50)).mean(axis=0) / rng.normal(0, 1, (500, 50)).std(axis=0)
    selected = rng.normal(0.08, 1, 500)
    one = O.deflated_sharpe_ratio(selected, trials, 1)["dsr"]
    many = O.deflated_sharpe_ratio(selected, trials, 1000)["dsr"]
    assert many < one
    sens = O.dsr_sensitivity(selected, trials, {"unique": 50, "effective": 12.3, "attempts": 400})
    assert set(sens["by_assumption"]) == {"unique", "effective", "attempts"}
    assert sens["min_dsr"] == sens["by_assumption"]["attempts"]
    assert "not dependence-robust" in sens["assumptions"]


def test_pbo_noise_is_near_half_and_planted_is_low():
    rng = np.random.default_rng(1)
    noise = rng.normal(0, 0.01, (1000, 20))
    assert 0.3 < O.probability_of_backtest_overfitting(noise)["pbo"] < 0.7
    planted = noise.copy()
    planted[:, 3] += 0.0015
    out = O.probability_of_backtest_overfitting(planted)
    assert out["pbo"] < 0.1 and out["splits"] == 252


@pytest.mark.parametrize("matrix, message", [
    (np.ones((100, 1)), "two strategies"), (np.r_[np.ones((1, 3)) * np.nan, np.ones((99, 3))], "Missing"),
    (np.random.default_rng(2).normal(size=(30, 3)), "Fewer than five"),
])
def test_pbo_refuses_invalid_inputs(matrix, message):
    with pytest.raises(StatisticalRefusal, match=message):
        O.probability_of_backtest_overfitting(matrix)


def test_pbo_combinatorial_budget_and_ties():
    with pytest.raises(StatisticalRefusal, match="budget"):
        O.probability_of_backtest_overfitting(np.random.default_rng(3).normal(size=(400, 3)), blocks=16)
    base = np.random.default_rng(4).normal(size=(200, 1))
    tied = np.hstack([base, base, np.random.default_rng(5).normal(size=(200, 2))])
    assert O.probability_of_backtest_overfitting(tied)["is_ties"] > 0


def test_cscv_refuses_constant_split_before_ranking():
    from autotrader.stats.overfitting import probability_of_backtest_overfitting

    x = np.column_stack((np.r_[np.zeros(10), np.arange(1., 11.)], np.arange(20.)))
    with pytest.raises(ValueError, match="Undefined CSCV split score"):
        probability_of_backtest_overfitting(x, blocks=4)
