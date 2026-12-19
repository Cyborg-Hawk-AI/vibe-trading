"""Known-answer tests for the Phase 3 infrastructure on synthetic data (no market data)."""
import hashlib
import math
from pathlib import Path

import numpy as np
import pytest

from autotrader.phase3 import candidates, decay, hypothesis_grammar, pathways, robustness

ROOT = Path(__file__).resolve().parents[2]


def test_max_drawdown_known_answer():
    assert robustness.max_drawdown([0.1, -0.5, 0.2]) == pytest.approx(0.5)
    assert robustness.max_drawdown([0.01] * 5) == 0.0


def test_stationary_bootstrap_mean_block_and_range():
    rng = np.random.default_rng(1)
    idx = robustness.stationary_bootstrap_indices(20_000, 8.0, rng)
    breaks = 1 + np.sum(idx[1:] != (idx[:-1] + 1) % 20_000)
    assert idx.min() >= 0 and idx.max() < 20_000
    assert 20_000 / breaks == pytest.approx(8.0, rel=0.1)


def test_monte_carlo_separates_signal_from_noise():
    rng = np.random.default_rng(2)
    strong = robustness.monte_carlo(rng.normal(0.002, 0.01, 750), resamples=300, seed=3, periods_per_year=252)
    z = rng.normal(0.0, 0.01, 750)
    null = robustness.monte_carlo(z - z.mean(), resamples=300, seed=3, periods_per_year=252)  # exact zero mean
    assert strong["sharpe_p05"] > 0 and strong["p_sharpe_le_0"] < 0.01
    assert 0.3 < null["p_sharpe_le_0"] < 0.7
    again = robustness.monte_carlo(rng.normal(0.0, 0.01, 750), resamples=10, seed=3, periods_per_year=252)
    assert again["seed"] == 3 and again["mean_block"] == math.ceil(750 ** (1 / 3))


def test_monte_carlo_refuses_missing_values():
    with pytest.raises(ValueError):
        robustness.monte_carlo([0.01] * 30 + [float("nan")], resamples=10, seed=0, periods_per_year=252)


def test_parameter_stability_plateau_versus_spike():
    plateau = {(i, j): 1.0 - 0.05 * (abs(i - 2) + abs(j - 2)) for i in range(5) for j in range(5)}
    spike = {k: (2.0 if k == (2, 2) else -0.1) for k in plateau}
    p, s = robustness.parameter_stability(plateau, (2, 2)), robustness.parameter_stability(spike, (2, 2))
    assert p["neighbours"] == 4 and p["retention"] == pytest.approx(0.95) and p["sign_share"] == 1.0
    assert s["retention"] < 0 and s["sign_share"] == 0.0


def test_regimes_are_ex_ante():
    rng = np.random.default_rng(4)
    m = rng.normal(0, 0.01, 600)
    a = robustness.ex_ante_vol_regimes(m)
    m2 = m.copy()
    m2[400:] *= 10                           # change the future only
    b = robustness.ex_ante_vol_regimes(m2)
    assert np.array_equal(a[:401], b[:401])   # label at t uses data up to t-1
    assert set(a[a >= 0]) <= {0, 1, 2} and (a[:252] == -1).all()
    perf = robustness.regime_performance(rng.normal(0.001, 0.01, 600), a)
    assert set(perf["regimes"]) <= {0, 1, 2} and perf["worst_t"] is not None


def test_ic_half_life_known_answer():
    rng = np.random.default_rng(5)
    T, N, phi = 600, 60, 0.7
    s = rng.normal(size=(T, N))
    r = rng.normal(scale=3.0, size=(T, N))
    for k in range(1, 8):
        r[k:] += phi ** (k - 1) * s[:-k]     # return at t+k responds to signal at t with weight phi^(k-1)
    ic = decay.ic_by_horizon(s, r, range(1, 6))
    assert ic[1] > ic[2] > ic[3] > 0
    hl = decay.half_life(ic)["half_life"]
    assert hl == pytest.approx(math.log(2) / -math.log(phi), rel=0.25)


def test_same_period_ic_is_refused():
    with pytest.raises(ValueError):
        decay.ic_by_horizon(np.zeros((20, 12)), np.zeros((20, 12)), [0])


def test_performance_trend_detects_decay():
    rng = np.random.default_rng(6)
    r = np.linspace(0.004, -0.002, 1000) + rng.normal(0, 0.002, 1000)
    out = decay.performance_trend(r, window=50)
    assert out["windows"] == 20 and out["slope"] < 0 and out["t"] < -3


PASSING = {"net_sharpe_annual": 0.9, "stress_2x_net_sharpe": 0.3, "fdr_adjusted_p": 0.01, "dsr": 0.97, "pbo": 0.08,
           "stability_retention": 0.8, "stability_sign_share": 1.0, "mc_sharpe_p05": 0.2, "mc_p_drawdown_gt_25": 0.01,
           "regime_positive_share": 1.0, "regime_worst_t": 0.5, "capacity_usd": 2e6, "half_life_periods": 20,
           "rebalance_periods": 5, "gross_only": False, "holdout_accessed": False, "unregistered_configuration": False,
           "leakage_check_failed": False, "data_use_class": "founder-only", "audience": "founder-only"}


def test_candidate_gate_fail_closed():
    assert candidates.evaluate(PASSING)["decision"] == "eligible_for_holdout"
    assert candidates.evaluate({**PASSING, "pbo": None})["decision"] == "incomplete"
    missing = dict(PASSING)
    missing.pop("holdout_accessed")
    assert candidates.evaluate(missing)["decision"] == "incomplete"
    assert candidates.evaluate({**PASSING, "pbo": 0.4})["decision"] == "reject"
    assert candidates.evaluate({**PASSING, "half_life_periods": 6})["decision"] == "reject"
    assert candidates.evaluate({**PASSING, "holdout_accessed": True})["decision"] == "reject"
    shared = candidates.evaluate({**PASSING, "audience": "collaborative"})
    assert shared["decision"] == "reject" and "founder-only" in shared["reasons"][0]


def test_pathways_closed_without_data_and_holdout_needs_custodian():
    empty = pathways.eligibility({"spec_registered": True, "custody_gate_closed": True})
    assert all(v["development_discovery"] == "closed" for v in empty.values())
    assert all(any("P3-DATA" in g for g in v["gaps"]) for v in empty.values())
    assert all(v["holdout_evaluation"] == "closed" for v in empty.values())


@pytest.mark.parametrize("change", [None, "untrusted", "incomplete", "nonfinite", "rights", "wrong_partition",
                                   "timestamps", "low_power", "low_ess", "missing_digest", "method"])
def test_pathway_verified_dataset_scope(change):
    record = dict(schema="phase3-dataset/1", batch="alpaca-crypto-2021-2023-b1", pathway="P-CRYPTO",
                  use_class="founder-only", permitted_uses=["diagnostic", "development"], partition="development",
                  observations=1300, complete=True, point_in_time_verified=True, integrity_verified=True,
                  timestamps_verified=True, instruments_verified=True, execution_feasible=True, coverage_verified=True,
                  missing_fraction=.01, approved_max_missing_fraction=.02, effective_sample_size=300,
                  required_effective_sample_size=250, power=.85, procedures=["EWC_T"])
    for field in ("snapshot", "manifest", "provenance", "coverage", "instrument", "rights", "analysis"):
        record[field + "_sha256"] = "a" * 64
    changes = {"incomplete": {"complete": False}, "rights": {"use_class": "invalid"},
               "wrong_partition": {"partition": "confirmation"}, "timestamps": {"timestamps_verified": False},
               "low_power": {"power": .7}, "low_ess": {"effective_sample_size": 30},
               "missing_digest": {"manifest_sha256": None}, "method": {"procedures": []}}
    record.update(changes.get(change, {}))
    anchors = {pathways.evidence_digest(record)} if change not in ("untrusted", "nonfinite") else set()
    if change == "nonfinite":
        record["power"] = float("inf")
    verdict = pathways.eligibility({"spec_registered": True, "audience": "founder-only", "dataset_evidence": [record]},
                                  trusted_evidence_sha256=anchors)["P-CRYPTO"]
    assert verdict["development_discovery"] == ("eligible" if change is None else "closed")
    assert verdict["holdout_evaluation"] == "closed"
    if change == "incomplete":
        assert verdict["development_diagnostics"] == "eligible"


def test_grammar_counts_every_configuration_and_refuses_unregistered():
    fam = hypothesis_grammar.generate("mom-xs-v1", "M1", {"lookback": [63, 126, 252], "skip": [0, 21]},
                                      horizons=[5, 21], universe="all-symbol XNAS/XNYS/ARCX",
                                      selection_protocol="nested walk-forward; BH_D2 q=.05")
    assert fam["declaration"]["search_budget"] == 12 == len(fam["hypotheses"])
    assert len({h["id"] for h in fam["hypotheses"]}) == 12
    again = hypothesis_grammar.generate("mom-xs-v1", "M1", {"skip": [0, 21], "lookback": [63, 126, 252]},
                                        horizons=[5, 21], universe="all-symbol XNAS/XNYS/ARCX",
                                        selection_protocol="nested walk-forward; BH_D2 q=.05")
    assert again["registration_digest"] == fam["registration_digest"]
    with pytest.raises(ValueError):
        hypothesis_grammar.generate("x", "M99", {"a": [1]}, horizons=[1], universe="u", selection_protocol="p")
    with pytest.raises(ValueError):
        hypothesis_grammar.generate("x", "M2", {"a": [1]}, horizons=[0], universe="u", selection_protocol="p")


def test_spec_registered_by_digest():
    from autotrader import phase2a_status
    spec = phase2a_status.PHASE_3_ENTRY["spec"]
    assert hashlib.sha256((ROOT / spec["path"]).read_bytes()).hexdigest() == spec["sha256"]


def test_constant_and_tied_signals_do_not_manufacture_ic():
    signal = np.ones((3, 12))
    returns = np.tile(np.arange(12), (3, 1))
    assert math.isnan(decay.ic_by_horizon(signal, returns, [1])[1])
    signal[:, 6:] = 2
    observed = decay.ic_by_horizon(signal, returns, [1])[1]
    reverse = decay.ic_by_horizon(signal[:, ::-1], returns[:, ::-1], [1])[1]
    assert observed == pytest.approx(reverse)
    assert observed < 1


def test_half_life_refuses_missing_or_nonfinite_first_horizon():
    for first in (float("nan"), float("inf")):
        assert decay.half_life({1: first, 2: .5, 3: .4, 4: .3})["half_life"] is None


@pytest.mark.parametrize(("key", "value"), [
    ("fdr_adjusted_p", -0.1), ("dsr", 1.5), ("pbo", False), ("net_sharpe_annual", float("inf")),
    ("capacity_usd", float("inf")), ("half_life_periods", float("nan")), ("rebalance_periods", 0),
])
def test_candidate_refuses_invalid_metrics(key, value):
    assert candidates.evaluate({**PASSING, key: value})["decision"] != "eligible_for_holdout"


@pytest.mark.parametrize(("grid", "horizons"), [
    ({"horizon": [1], "lookback": [10]}, [1]),
    ({"lookback": []}, [1]),
    ({"lookback": [10]}, [1.5]),
    ({"lookback": [float("nan")]}, [1]),
])
def test_grammar_refuses_ambiguous_or_nonfinite_grid(grid, horizons):
    with pytest.raises(ValueError):
        hypothesis_grammar.generate("x", "M2", grid, horizons=horizons, universe="u", selection_protocol="p")
