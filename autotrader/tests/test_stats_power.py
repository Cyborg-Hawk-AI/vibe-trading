"""Workstream C: power references, MDE, MinTRL and sample adequacy."""

import math

import pytest
from scipy import stats

from autotrader.stats import power as P


def test_iid_power_reduces_to_alpha_under_null_and_matches_normal_approximation():
    assert P.iid_power(0.0, 500) == pytest.approx(0.05, abs=1e-9)
    assert P.iid_power(0.0, 500, sided="two") == pytest.approx(0.05, abs=1e-9)
    effect, n = 0.1, 800
    normal = stats.norm.sf(stats.norm.ppf(0.95) - effect * math.sqrt(n))
    assert P.iid_power(effect, n) == pytest.approx(normal, abs=0.01)


def test_mde_and_required_n_are_inverse():
    effect = P.minimum_detectable_effect(400, 0.8)
    assert P.iid_power(effect, 400) == pytest.approx(0.8, abs=1e-6)
    assert P.required_observations(effect, 0.8) in range(395, 420)
    assert P.minimum_detectable_effect(400, 0.8, dependence_factor=2.0) > effect


def test_min_track_record_length_hand_computed():
    z = stats.norm.ppf(0.95)
    assert P.minimum_track_record_length(0.1, 0.0, 0.0, 3.0) == pytest.approx(1 + (1 + 0.5 * 0.01) * (z / 0.1) ** 2)
    assert P.minimum_track_record_length(0.1, 0.1, 0.0, 3.0) == math.inf
    assert P.minimum_track_record_length(0.1, 0.0, -1.0, 6.0) > P.minimum_track_record_length(0.1, 0.0, 0.0, 3.0)


def test_simulated_power_agrees_with_analytic_under_iid():
    effect = P.minimum_detectable_effect(252, 0.5)
    sim = P.simulated_power(effect, 252, 0.0, replications=600, seed=3)
    assert abs(sim["power"] - P.iid_power(effect, 252)) <= 3 * sim["mc_se"] + 0.03


def test_nonsignificance_is_not_evidence_of_absence():
    assert P.interpret_nonsignificance(ci_upper=0.03, threshold=0.02) == "insufficient_evidence"
    assert P.interpret_nonsignificance(ci_upper=0.01, threshold=0.02) == "evidence_effect_below_threshold"


def test_training_durations_use_calendars_only():
    rows = {(r["interval"], r["market"]): r for r in P.available_training_durations()}
    daily = rows[("1D", "equity")]
    assert 280 <= daily["bars_upper_bound"] <= 300  # 2024-07-01 .. 2025-08-29 NYSE sessions
    assert rows[("1D", "crypto")]["sessions_or_days"] == 427
    assert rows[("5m", "equity")]["bars_upper_bound"] > 50 * daily["bars_upper_bound"]
    # The bar count rises with frequency; effective information about the mean does not.
    assert P.ci_half_width(daily["bars_upper_bound"]) * math.sqrt(252) > 1.8
