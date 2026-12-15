"""Synthetic known-answer tests for portfolio research and capital-efficiency arithmetic."""
import numpy as np
import pytest

from autotrader.phase3 import capital_efficiency as C, hypothesis_inventory as HI, portfolio as P, qualification as Q


def test_risk_contributions_sum_to_vol_and_inverse_vol_exact():
    cov = np.array([[.04, .01], [.01, .09]])
    w = np.array([.6, .4])
    rc = P.risk_contributions(w, cov)
    assert rc["contribution"].sum() == pytest.approx(rc["vol"]) and rc["share"].sum() == pytest.approx(1)
    g = np.random.default_rng(0)
    R = g.normal(0, [.01, .02, .04], (5000, 3))
    w = P.weights("inverse_vol", R)
    assert w == pytest.approx(np.array([4, 2, 1]) / 7, rel=.05)


def test_residual_correlation_removes_common_factor():
    g = np.random.default_rng(1)
    f = g.normal(size=4000)
    R = np.column_stack([f + g.normal(size=4000) * .5, f + g.normal(size=4000) * .5])
    c = P.correlations(R, f)
    assert c["raw"][0, 1] > .7 and abs(c["residual"][0, 1]) < .05
    assert P.redundancy(R) == [(0, 1, pytest.approx(c["raw"][0, 1]))]


def test_walk_forward_weights_never_use_future_rows():
    g = np.random.default_rng(2)
    R = g.normal(0, .01, (400, 4))
    a = P.walk_forward(R, "min_variance_shrunk", 100, 20)["returns"]
    R2 = R.copy()
    R2[300:] *= 5                                         # change the future only
    b = P.walk_forward(R2, "min_variance_shrunk", 100, 20)["returns"]
    assert np.array_equal(a[:300], b[:300], equal_nan=True) and not np.array_equal(a, b, equal_nan=True)


def test_band_reduces_turnover_and_costs_are_charged():
    g = np.random.default_rng(3)
    R = g.normal(0, .01, (600, 3))
    t0 = P.walk_forward(R, "inverse_vol", 100, 5)["turnover"].sum()
    t1 = P.walk_forward(R, "inverse_vol", 100, 5, band=.05)["turnover"].sum()
    assert t1 < t0
    free = P.walk_forward(R, "equal", 100, 5)
    paid = P.walk_forward(R, "equal", 100, 5, cost_per_turnover=.001)
    assert np.nansum(paid["returns"]) < np.nansum(free["returns"])


def test_vol_target_and_drawdown_control():
    g = np.random.default_rng(4)
    r = g.normal(0, .02, 20000)
    v = P.vol_target(r, .10, 60, periods=252, cap=10)
    assert np.nanstd(v) * np.sqrt(252) == pytest.approx(.10, rel=.05)
    crash = np.r_[np.full(10, -.05), np.full(10, .01)]
    out = P.drawdown_control(crash, .2, 5)
    assert (out[5:10] == 0).all()


def test_capital_efficiency_shape():
    small = C.scenario("etf_monthly_5", 500, fixed_monthly=99.0)
    big = C.scenario("etf_monthly_5", 100_000, fixed_monthly=99.0)
    assert small["fixed_cost_drag_annual"] == pytest.approx(12 * 99 / 500)
    assert big["total_cost_drag_annual"] < small["total_cost_drag_annual"]
    alts_small, alts_big = C.scenario("crypto_weekly_10_alts", 1_000), C.scenario("crypto_weekly_10_alts", 1_000_000)
    assert alts_big["variable_cost_drag_annual"] > alts_small["variable_cost_drag_annual"]   # impact grows with size
    assert C.minimum_viable_capital("etf_monthly_5", .0, fixed_monthly=0) is None
    assert len(C.table()) == len(C.PROFILES) * len(C.CAPITAL) * 3


def test_power_arithmetic_and_inventory():
    assert Q.mde_sharpe(1.0) == pytest.approx(1.6449 + .8416, abs=1e-3)
    assert Q.power_at(Q.mde_sharpe(3.0, 61), 3.0, 61) == pytest.approx(.8, abs=1e-6)
    s = HI.schedule(set())
    assert s["runnable"] == [] and "A1" not in s["blocked"]                    # rejected entries never rescheduled
    all_gates = {g for h in HI.INVENTORY for g in h["gates"]}
    assert len(HI.schedule(all_gates, max_items=3)["runnable"]) == 3
    assert HI.totals()["tested_configurations"] == 61
