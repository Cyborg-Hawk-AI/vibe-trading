"""Workstream B: hypothesis-test mechanics, null construction and refusal."""

import math

import numpy as np
import pytest
from scipy import stats

from autotrader.stats import inference as I
from autotrader.stats.returns import StatisticalRefusal, long_run_variance


def ar1(n, rho, seed, mean=0.0, scale=0.01):
    rng = np.random.default_rng(seed)
    e = rng.normal(0, scale, n)
    x = np.empty(n)
    x[0] = e[0] / math.sqrt(1 - rho ** 2)
    for t in range(1, n):
        x[t] = rho * x[t - 1] + e[t]
    return x + mean


def test_hac_test_matches_hand_formula():
    x = ar1(500, 0.2, 1, mean=0.001)
    out = I.hac_mean_test(x, 0.0002)
    se = math.sqrt(long_run_variance(x) / len(x))
    t = (np.mean(x) - 0.0002) / se
    assert out["statistic"] == pytest.approx(t)
    assert out["p_value"] == pytest.approx(stats.t.sf(t, len(x) - 1))
    assert out["ci"][0] < np.mean(x) < out["ci"][1]


def test_stationary_bootstrap_block_structure():
    rng = np.random.default_rng(0)
    idx = I.stationary_bootstrap_indices(1000, 200, 10.0, rng)
    assert idx.shape == (200, 1000) and idx.min() >= 0 and idx.max() < 1000
    continuations = np.mean((idx[:, 1:] - idx[:, :-1]) % 1000 == 1)
    assert continuations == pytest.approx(0.9, abs=0.01)  # mean block length 10
    iid = I.stationary_bootstrap_indices(1000, 50, 1.0, rng)
    assert np.mean((iid[:, 1:] - iid[:, :-1]) % 1000 == 1) < 0.01


def test_politis_white_block_grows_with_dependence():
    assert I.politis_white_block_length(ar1(2000, 0.0, 2)) < 3
    assert I.politis_white_block_length(ar1(2000, 0.45, 3)) > 4


def test_bootstrap_null_is_recentred_and_deterministic():
    pos = ar1(600, 0.2, 4, mean=0.004)
    neg = ar1(600, 0.2, 4, mean=-0.004)
    assert I.bootstrap_mean_test(pos, seed=1)["p_value"] < 0.01
    assert I.bootstrap_mean_test(neg, seed=1)["p_value"] > 0.99
    assert I.bootstrap_mean_test(pos, seed=1) == I.bootstrap_mean_test(pos, seed=1)


def test_sharpe_test_direction_and_threshold():
    x = ar1(1000, 0.1, 5, mean=0.002)
    assert I.hac_sharpe_test(x, 0.0)["p_value"] < I.hac_sharpe_test(x, 0.15)["p_value"]


@pytest.mark.parametrize("x, status", [
    (ar1(500, 0.8, 6), "assumption_violation"), (np.random.default_rng(1).normal(size=30), "insufficient_evidence"),
])
def test_prerequisite_violations_refuse(x, status):
    with pytest.raises(StatisticalRefusal) as caught:
        I.hac_mean_test(x)
    assert caught.value.status == status


def test_claims_are_distinct_and_benchmark_is_required():
    r = ar1(500, 0.1, 7, mean=0.001)
    assert I.evaluate_claim("benchmark_outperformance", returns=r, periods_per_year=252)["status"] == "unavailable"
    positive = I.evaluate_claim("positive_expected_return", returns=r, periods_per_year=252)
    relative = I.evaluate_claim("benchmark_outperformance", returns=r, periods_per_year=252, benchmark=r * 0.9)
    economic = I.evaluate_claim("economic_viability", returns=r, periods_per_year=252, benchmark=r * 0.9)
    assert positive["estimate"] != relative["estimate"]
    assert economic["delta_annual"] == 0.02 and economic["p_value"] > relative["p_value"]
    with pytest.raises(ValueError, match="predictive_signal"):
        I.evaluate_claim("predictive_signal", returns=r, periods_per_year=252)


def _signal_world(beta, seed, n=600):
    rng = np.random.default_rng(seed)
    signal = ar1(n, 0.3, seed + 100, scale=1.0)
    asset = beta * np.r_[0.0, signal[:-1]] + rng.normal(0, 0.01, n)

    def run(sig):  # causal: position decided at t-1, cost on position changes
        position = np.sign(np.r_[0.0, sig[:-1]])
        return position * asset - 0.0001 * np.abs(np.diff(np.r_[0.0, position]))
    return run, signal


def test_signal_randomization_detects_planted_signal_and_not_noise():
    run, signal = _signal_world(0.004, 8)
    assert I.signal_randomization_test(run, signal, min_shift=20, replications=199, seed=1)["p_value"] < 0.02
    run, signal = _signal_world(0.0, 9)
    assert I.signal_randomization_test(run, signal, min_shift=20, replications=199, seed=1)["p_value"] > 0.05
