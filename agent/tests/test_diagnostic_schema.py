"""Adversarial checks for diagnostic records and replay binding."""

from copy import deepcopy

import pandas as pd
import pytest

from backtest.diagnostic_schema import historical_status, verify_record
from backtest.validation import run_validation, verify_diagnostic_run

BINDING = {f"{name}_sha256": "a" * 64 for name in ("candidate", "cohort", "evidence", "runtime")}
BINDING["attempt_id"] = "b" * 32
CONFIG = {"validation": {"walk_forward": {"n_windows": 2}, "bootstrap": {"n_bootstrap": 12}}}


@pytest.fixture
def sample():
    equity = pd.Series([100., 100.7, 100.9, 100.4, 103., 100.2, 102., 102.3, 101.4],
                       index=pd.date_range("2025-02-01", periods=9))
    args = (CONFIG, equity, [], 100., 252)
    return args, run_validation(*args, identity=BINDING)


@pytest.mark.parametrize("invalid", [
    {}, {"irrelevant": 1}, {"status": False}, {"sample_count": 2}, {"version": 3},
    {"inference": "diagnostic_only"}, {"inference": "significant"},
    {"metrics": {"total_return": None}}, {"metrics": {"total_return": float("nan")}},
    {"metrics": {"compounded_return": float("inf")}}, {"metrics": {"consistency_rate": 1.5}},
    {"metrics": {"segmentation": "walk_forward_retrained"}}, {"metrics": {"n_windows": 3}},
    {"metrics": {"total_return": 0.5}}, {"metrics": {"return_basis": "window_first_mark"}},
])
def test_malformed_completions_refused(sample, invalid):
    _, records = sample
    original = records["walk_forward"]
    if not invalid:
        forged = invalid
    elif "metrics" in invalid:
        forged = dict(original, metrics=dict(original["metrics"], **invalid["metrics"]))
    else:
        forged = dict(original, **invalid)
    with pytest.raises(ValueError):
        verify_record(forged, "walk_forward", identity=BINDING)


def test_window_return_tampering_breaks_reconciliation(sample):
    _, records = sample
    forged = deepcopy(records["walk_forward"])
    forged["metrics"]["windows"][0]["return"] += 0.01
    with pytest.raises(ValueError):
        verify_record(forged, "walk_forward", identity=BINDING)


def test_exact_reproducibility_and_fabricated_success(sample):
    args, records = sample
    assert records["walk_forward"]["status"] == "completed"
    assert run_validation(*args, identity=BINDING) == records
    assert verify_diagnostic_run(records, *args, BINDING) == {"walk_forward": "completed", "bootstrap": "quarantined"}
    tampered = deepcopy(records)
    tampered["walk_forward"]["metrics"]["sharpe_std"] += 1  # schema-valid but not reproducible
    verify_record(tampered["walk_forward"], "walk_forward", identity=BINDING)
    with pytest.raises(ValueError):
        verify_diagnostic_run(tampered, *args, BINDING)
    with pytest.raises(ValueError):
        verify_diagnostic_run({}, *args, BINDING)
    with pytest.raises(ValueError):
        verify_record(records["walk_forward"], "walk_forward", identity=dict(BINDING, evidence_sha256="c" * 64))
    with pytest.raises(ValueError):
        verify_record(records["walk_forward"], "walk_forward", series_sha256="c" * 64)


def test_quarantined_methods_cannot_be_forged_into_completion(sample):
    args, records = sample
    quarantined = records["bootstrap"]
    assert quarantined["status"] == "quarantined" and quarantined["metrics"] is None
    assert quarantined["inference"] == "invalid_quarantined"
    verify_record(quarantined, "bootstrap", identity=BINDING, require_complete=False)
    with pytest.raises(ValueError):
        verify_record(quarantined, "bootstrap", identity=BINDING)  # can never satisfy a completion requirement
    for forged in (dict(quarantined, status="completed"), dict(quarantined, inference="descriptive_only"),
                   dict(quarantined, metrics={"observed_sharpe": 1.}), dict(quarantined, error="ok")):
        with pytest.raises(ValueError):
            verify_record(forged, "bootstrap", identity=BINDING, require_complete=False)
    forged = deepcopy(records)
    forged["bootstrap"] = dict(quarantined, status="completed", inference="diagnostic_only", version=1)
    with pytest.raises(ValueError):
        verify_diagnostic_run(forged, *args, BINDING)


def test_historical_v1_records_are_labelled_invalid_not_authoritative():
    for method, label in {"monte_carlo": "invalid_trade_permutation_null_and_annualization",
                          "bootstrap": "invalid_iid_bootstrap_of_dependent_returns",
                          "walk_forward": "superseded_defective_boundary_and_initial_capital_accounting"}.items():
        assert historical_status({"version": 1, "method": method}) == label
    assert historical_status({"version": 2, "method": "bootstrap"}) == "invalid_quarantined"
    assert historical_status({"version": 2, "method": "walk_forward"}) == "descriptive_only"


def test_nonfinite_and_computationally_insufficient_observations_are_distinct(sample, monkeypatch):
    args, _ = sample
    config, equity, trades, initial, annualization = args
    assert run_validation(config, equity.iloc[:4], trades, initial)["walk_forward"]["status"] == "unavailable"
    assert run_validation(config, equity * 0 + 100, trades, initial)["walk_forward"]["status"] == "unavailable"
    assert run_validation({"validation": {"not_supported": {}}}, equity, trades, initial)["not_supported"]["status"] == "inapplicable"
    missing = equity.copy()
    missing.iloc[2] = float("inf")
    assert run_validation(config, missing, trades, initial)["walk_forward"]["status"] == "failed"
    assert run_validation(config, missing, trades, initial)["bootstrap"]["status"] == "quarantined"
    monkeypatch.setattr("backtest.validation.walk_forward_analysis", lambda *_a, **_k: {"windows": []})
    assert run_validation(*args, identity=BINDING)["walk_forward"]["status"] == "incomplete"
