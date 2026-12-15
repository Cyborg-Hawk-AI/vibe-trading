"""Independent adversarial probes of the model-risk remediation (a1c979e), written separately from its own tests."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from autotrader.phase3 import candidates, crypto_m6, decay, hypothesis_grammar, pathways


def _passing():
    return {"net_sharpe_annual": 1.0, "stress_2x_net_sharpe": .5, "fdr_adjusted_p": .01, "dsr": .99, "pbo": .1,
            "stability_retention": .8, "stability_sign_share": 1.0, "mc_sharpe_p05": .2, "mc_p_drawdown_gt_25": .01,
            "regime_positive_share": 1.0, "regime_worst_t": 0.5, "capacity_usd": 1e6, "half_life_periods": 30,
            "rebalance_periods": 5, "gross_only": False, "holdout_accessed": False, "unregistered_configuration": False,
            "leakage_check_failed": False, "data_use_class": "founder-only", "audience": "founder-only"}


@pytest.mark.parametrize("key,bad", [("dsr", 1.5), ("pbo", -0.1), ("fdr_adjusted_p", math.inf), ("net_sharpe_annual", True),
                                     ("capacity_usd", "1e9"), ("mc_p_drawdown_gt_25", 2.0), ("half_life_periods", -1),
                                     ("rebalance_periods", 0), ("half_life_periods", math.inf)])
def test_invalid_dossier_values_never_pass(key, bad):
    d = _passing()
    assert candidates.evaluate(d)["decision"] == "eligible_for_holdout"
    d[key] = bad
    assert candidates.evaluate(d)["decision"] != "eligible_for_holdout"


def test_constant_signal_rank_ic_is_not_spurious():
    g = np.random.default_rng(0)
    r = g.normal(size=(60, 12))
    const = np.ones((60, 12))
    assert all(math.isnan(v) for v in decay.ic_by_horizon(const, r, [1, 2]).values())
    ties = np.tile(np.r_[np.zeros(6), np.ones(6)], (60, 1))       # tied ranks: average ranks, no order artefact
    ic = decay.ic_by_horizon(ties, np.tile(np.arange(12.0), (60, 1)), [1])[1]
    assert ic == pytest.approx(np.corrcoef(np.r_[np.full(6, 3.5), np.full(6, 9.5)], np.arange(1, 13))[0, 1])
    for bad in ([0], [1.0], [True]):
        with pytest.raises(ValueError):
            decay.ic_by_horizon(const, r, bad)


@pytest.mark.parametrize("grid,h", [({}, [1]), ({"a": []}, [1]), ({"a": [1], "horizon": [2]}, [1]), ({"a": [1]}, [1.0]),
                                    ({"a": [1]}, [True]), ({"a": [1]}, []), ({"a": [float("nan")]}, [1])])
def test_malformed_grids_refused(grid, h):
    with pytest.raises(ValueError):
        hypothesis_grammar.generate("F", "M6", grid, horizons=h, universe="u", selection_protocol="s")


def _record(**kw):
    r = {"schema": "phase3-dataset/1", "batch": "alpaca-crypto-2021-2023-b1", "pathway": "P-CRYPTO",
         **{k: "a" * 64 for k in ("snapshot_sha256", "manifest_sha256", "provenance_sha256", "coverage_sha256",
                                  "instrument_sha256", "rights_sha256", "analysis_sha256")},
         "use_class": "founder-only", "permitted_uses": ["diagnostic", "development"], "partition": "development",
         "integrity_verified": True, "timestamps_verified": True, "instruments_verified": True, "observations": 19059,
         "complete": True, "point_in_time_verified": True, "execution_feasible": True, "coverage_verified": True,
         "missing_fraction": 0.0, "approved_max_missing_fraction": .05, "effective_sample_size": 1000,
         "required_effective_sample_size": 500, "power": .8, "procedures": ["EWC_T"]}
    r.update(kw)
    return r


def _elig(records, trusted=None):
    state = {"spec_registered": True, "audience": "founder-only", "dataset_evidence": records}
    t = frozenset(pathways.evidence_digest(r) for r in records) if trusted is None else trusted
    return pathways.eligibility(state, trusted_evidence_sha256=t)["P-CRYPTO"]


def test_untrusted_or_incomplete_evidence_fails_closed():
    good = _record()
    if any(m not in pathways.DEVELOPMENT_SUPPORTED for m in pathways.PATHWAYS["P-CRYPTO"]["procedures"]):
        pytest.skip("pathway procedures not development-supported")
    good["procedures"] = list(pathways.PATHWAYS["P-CRYPTO"]["procedures"])
    assert _elig([good])["development_discovery"] == "eligible"
    assert _elig([good], trusted=frozenset())["development_discovery"] == "closed"          # not independently pinned
    assert _elig([{**good, "complete": False}])["development_discovery"] == "closed"         # incomplete batch
    diag = _elig([{**good, "complete": False, "permitted_uses": ["diagnostic"]}])
    assert diag["development_discovery"] == "closed" and diag["development_diagnostics"] == "eligible"
    assert _elig([{**good, "power": .5}])["development_discovery"] == "closed"
    assert _elig([{**good, "effective_sample_size": 100}])["development_discovery"] == "closed"
    assert _elig([{**good, "use_class": "founder-only"}], None)["holdout_evaluation"] == "closed"
    split = [_record(batch="alpaca-crypto-2021-2023-b1", observations=600), _record(batch="alpaca-crypto-2021-2023-b2", observations=600)]
    for s in split:
        s["procedures"] = good["procedures"]
    assert _elig(split)["development_discovery"] == "closed"                                  # floors are not summed
    with pytest.raises(RuntimeError):
        _elig([good, json.loads(json.dumps(good))])


def test_pc_m6_001_registration_unchanged_by_remediation():
    from pathlib import Path
    published = json.loads((Path(__file__).parents[1] / "phase3/registrations/PC-M6-001.json").read_text())
    assert json.loads(json.dumps(crypto_m6.registration())) == published
