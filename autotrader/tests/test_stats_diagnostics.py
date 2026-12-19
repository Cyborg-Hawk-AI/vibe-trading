"""Workstream I: evidence-bound statistical records and governance separation."""

import json

import numpy as np
import pandas as pd
import pytest

from autotrader.execution_evidence import persist
from autotrader.registry import Registry
from autotrader.simulator import SimulationResult
from autotrader.stats import diagnostics as D
from autotrader.stats.multiplicity import family_declaration
from autotrader.stats.protocol import PROTOCOL, protocol_digest
from autotrader.stats.returns import StatisticalRefusal
from autotrader.tests.managed_fixture import bind, managed_metadata

BINDING = {key: "f" * 64 for key in D.BINDING_KEYS}
COMPLETED = {"status": "completed", "p_value": 0.004, "estimate": 0.001, "n": 600, "ci": [0.0, 0.002]}
HISTORY = {"family": {"name": "fam", "search_budget": 5}, "sha256": "h" * 64, "unique_hypotheses": 3, "budget_exhausted": False}


def record(**kw):
    args = dict(binding=BINDING, claim="positive_expected_return", result=COMPLETED, method="hac_mean_t", method_config={},
                history=HISTORY, seeds=[], calibration="calibrated")
    args.update(kw)
    return D.statistical_record(**args)


def test_significance_requires_calibration_family_and_budget():
    for updates in ({}, {"calibration": "calibration_failure"}, {"history": None},
                    {"history": dict(HISTORY, budget_exhausted=True)}):
        rec = record(**updates)
        assert rec["statistical_significance"] is None and rec["family_adjusted_p_value"] is None


@pytest.mark.parametrize("bad", [-1., 1.1, float("nan"), float("inf")])
def test_probability_domain(bad):
    with pytest.raises(ValueError, match="Invalid p-value"):
        record(result=dict(COMPLETED, p_value=bad))


def test_rehashed_invalid_probability_is_refused():
    forged = record()
    forged["raw_p_value"] = forged["result"]["p_value"] = -1.
    forged["sha256"] = D.digest({k: v for k, v in forged.items() if k != "sha256"})
    with pytest.raises(ValueError, match="Invalid p-value"):
        D.verify_statistical_record(forged)


def test_no_record_confers_validation_or_live_authority():
    rec = record(claim="economic_viability")
    assert rec["economic_viability"] is None
    assert rec["live_eligibility"] is False and rec["external_validation"] == "disabled"
    D.verify_statistical_record(rec)
    for field, value in (("live_eligibility", True), ("external_validation", "passed"),
                         ("research_eligibility", "eligible")):
        forged = dict(rec, **{field: value})
        forged["sha256"] = D.digest({k: v for k, v in forged.items() if k != "sha256"})
        with pytest.raises(ValueError, match="authority"):
            D.verify_statistical_record(forged)
    with pytest.raises(ValueError, match="digest"):
        D.verify_statistical_record(dict(rec, statistical_significance=False))
    forged = dict(record(calibration="calibration_failure"), statistical_significance=True)
    forged["sha256"] = D.digest({k: v for k, v in forged.items() if k != "sha256"})
    with pytest.raises(ValueError, match="authority"):
        D.verify_statistical_record(forged)
    with pytest.raises(ValueError, match="bind"):
        record(binding=dict(BINDING, dataset_sha256=""))


def test_calibration_status_is_bound_to_protocol_and_sample_size(tmp_path):
    source = tmp_path / "status.json"
    assert D.calibration_status("hac_mean_t", 600, source=source) == "uncalibrated_method"
    source.write_text(json.dumps({"protocol_sha256": "0" * 64, "passing_sample_sizes": {"hac_mean_t": [252, 504]}}))
    assert D.calibration_status("hac_mean_t", 600, source=source) == "uncalibrated_method"
    source.write_text(json.dumps({"protocol_sha256": protocol_digest(),
                                  "passing_sample_sizes": {"hac_mean_t": [252, 504]}}))
    assert D.calibration_status("hac_mean_t", 600, source=source) == "uncalibrated_method"
    assert D.calibration_status("hac_mean_t", 2000, source=source) == "uncalibrated_method"
    assert D.calibration_status("hac_mean_t", 100, source=source) == "uncalibrated_method"
    assert D.calibration_status("hac_sharpe", 600, source=source) == "uncalibrated_method"


def synthetic_evidence(n=400, seed=0):
    rng = np.random.default_rng(seed)
    stamps = pd.bdate_range("2024-07-01", periods=n + 5, tz="UTC")
    grid = [[str(t.date()), t.isoformat(), (t + pd.Timedelta(hours=6)).isoformat()] for t in stamps]
    equity = 100_000 * np.cumprod(1 + rng.normal(0.0004, 0.01, n))
    return {"version": 2, "status": "completed", "cohort": {"lead_bars": 5}, "grid": grid,
            "initial_equity": 100_000.0, "bars_per_year": 252,
            "observations": [{"equity": float(e), "fees": 0.0, "financing": 0.0} for e in equity], "events": []}


def test_training_trial_diagnostic_binds_evidence_and_search_history(tmp_path):
    registry = Registry(tmp_path / "diag.db")
    family = family_declaration("fam", search_budget=5, selection_protocol="max-HAC-t", hypothesis_scope="synthetic")
    exp = registry.start_experiment("equities", "train", managed_metadata(research_family=family, dataset="d1"))
    attempt = registry.journal.prepare_generation(exp, 0, [({"g": 1}, "seed", None, "1D")], 1)[0]
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    ref = persist(registry.evidence_root, synthetic_evidence())
    result = dict(bind(SimulationResult({"g": 1}, "g1", "equities", True).to_dict()), execution_evidence=ref)
    registry.record_attempt_result(attempt, result)
    trial_id = registry._conn.execute("SELECT id FROM research_trials").fetchone()[0]
    rec = D.diagnose_training_trial(registry, trial_id, "positive_expected_return", calibration_source=tmp_path / "none")
    D.verify_statistical_record(rec)
    assert rec["binding"]["evidence_sha256"] == ref["sha256"]
    assert rec["research_family"] == "fam" and rec["search_history_sha256"]
    assert rec["computation_status"] == "completed" and rec["calibration_status"] == "uncalibrated_method"
    assert rec["statistical_significance"] is None and rec["protocol_version"] == PROTOCOL["version"]
    registry._conn.execute("UPDATE research_experiments SET partition = 'validation'")
    registry._conn.commit()
    with pytest.raises(ValueError, match="projection does not match journal"):  # tampering is refused
        D.diagnose_training_trial(registry, trial_id, "positive_expected_return")
    with pytest.raises(StatisticalRefusal, match="Unknown"):
        D.diagnose_training_trial(registry, trial_id + 99, "positive_expected_return")
    registry.close()


def test_unmanaged_legacy_trial_is_refused(tmp_path):
    registry = Registry(tmp_path / "legacy.db")
    exp = registry.start_experiment("equities", "train", {"note": "legacy uncohorted"})
    attempt = registry.journal.prepare_generation(exp, 0, [({"g": 1}, "seed", None, "1D")], 1)[0]
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    registry.record_attempt_result(attempt, SimulationResult({"g": 1}, "g1", "equities", True).to_dict())
    trial_id = registry._conn.execute("SELECT id FROM research_trials").fetchone()[0]
    with pytest.raises(StatisticalRefusal, match="managed training"):
        D.diagnose_training_trial(registry, trial_id, "positive_expected_return")
    registry.close()
