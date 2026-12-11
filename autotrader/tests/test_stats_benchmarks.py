"""Workstream G: benchmark accounting, causality, controls and attribution."""

import numpy as np
import pytest

from autotrader.stats import benchmarks as B


def assets(seed=0, n=500, k=3):
    return np.random.default_rng(seed).normal(0.0005, 0.01, (n, k))


def test_buy_and_hold_hand_computed_with_drift_and_entry_cost():
    a = np.array([[0.0, 0.0], [0.10, 0.0], [0.0, -0.5]])
    out = B.buy_and_hold(a, cost_rate=0.001)
    assert out[1] == pytest.approx(0.05 - 0.001)
    # values after t1: 0.55, 0.5 -> after t2: 0.55, 0.25 => 0.8 / 1.05 - 1
    assert out[2] == pytest.approx(0.8 / 1.05 - 1)
    static = np.tile([0.5, 0.5], (3, 1))
    assert B.portfolio_returns(static, a, 0.001)[1] == pytest.approx(out[1])


def test_cash_and_cost_convention_are_shared():
    a = assets()
    assert not B.cash(a).any()
    w = np.zeros_like(a)
    w[10:, 0] = 1.0
    out = B.portfolio_returns(w, a, 0.002)
    assert out[11] == pytest.approx(a[11, 0] - 0.002)
    assert out[10] == 0.0


@pytest.mark.parametrize("rule", [B.momentum, B.mean_reversion])
def test_rule_benchmarks_are_causal(rule):
    a = assets(1)
    base = rule(a, 0.001)
    future = a.copy()
    future[300:] = np.random.default_rng(9).normal(0, 0.05, future[300:].shape)
    assert np.array_equal(rule(future, 0.001)[:300], base[:300])
    assert np.all(base[:6] == 0)  # warmup: no position before the lookback is observable


def test_randomized_exposure_preserves_exposure_and_turnover():
    a = assets(2)
    rng = np.random.default_rng(3)
    w = (rng.random(a.shape) > 0.6).astype(float) / 3
    controls = B.randomized_exposure(w, a, 0.001, controls=20, seed=4)
    assert controls.shape == (20, len(a))
    shifted = np.roll(w, 37, axis=0)
    assert np.abs(shifted).mean() == pytest.approx(np.abs(w).mean())


def test_factor_attribution_separates_beta_from_alpha():
    rng = np.random.default_rng(5)
    market = rng.normal(0.0004, 0.01, 3000)
    r = 0.0002 + 1.3 * market + rng.normal(0, 0.002, 3000)
    out = B.factor_attribution(r, market)
    assert out["betas"][0] == pytest.approx(1.3, abs=0.02)
    assert out["alpha"] == pytest.approx(0.0002, abs=0.0001)
    assert out["alpha_t"] > 3
    no_alpha = B.factor_attribution(1.3 * market + rng.normal(0, 0.002, 3000), market)
    assert abs(no_alpha["alpha_t"]) < 3 and no_alpha["explained_by_exposure"] > 0


def test_suite_and_refusals():
    a = assets(6)
    suite = B.benchmark_suite(a, 0.001)
    assert set(suite) == {"cash", "buy_and_hold", "momentum", "mean_reversion"}
    assert all(len(v) == len(a) for v in suite.values())
    with pytest.raises(B.StatisticalRefusal):
        B.buy_and_hold(np.r_[a[:5], [[np.nan] * 3]])
