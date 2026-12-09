"""Adversarial checks for diagnostic records and replay binding."""

from copy import deepcopy

import pandas as pd
import pytest

from backtest.diagnostic_schema import verify_record
from backtest.validation import run_validation, verify_diagnostic_run

BINDING = {f"{name}_sha256": "a" * 64 for name in ("candidate", "cohort", "evidence", "runtime")}
BINDING["attempt_id"] = "b" * 32
CONFIG = {"validation": {"bootstrap": {"n_bootstrap": 12}}}


@pytest.fixture
def sample():
    equity = pd.Series([100., 100.7, 100.9, 100.4, 103., 100.2, 102., 102.3, 101.4],
                       index=pd.date_range("2025-02-01", periods=9))
    args = (CONFIG, equity, [], 100., 252)
    return args, run_validation(*args, identity=BINDING)


@pytest.mark.parametrize("invalid", [
    {}, {"irrelevant": 1}, {"status": False}, {"sample_count": 2},
    {"metrics": {"observed_sharpe": None}}, {"metrics": {"observed_sharpe": float("nan")}},
    {"metrics": {"observed_sharpe": float("inf")}}, {"metrics": {"prob_positive": 1.5}},
    {"metrics": {"ci_lower": 2, "median_sharpe": 1, "ci_upper": 0}}, {"metrics": {"n_bootstrap": 3}},
])
def test_malformed_completions_refused(sample, invalid):
    _, records = sample
    original = records["bootstrap"]
    if not invalid:
        forged = invalid
    elif "metrics" in invalid:
        forged = dict(original, metrics=dict(original["metrics"], **invalid["metrics"]))
    else:
        forged = dict(original, **invalid)
    with pytest.raises(ValueError):
        verify_record(forged, "bootstrap", identity=BINDING)


def test_exact_reproducibility_and_fabricated_success(sample):
    args, records = sample
    assert records["bootstrap"]["status"] == "completed"
    assert run_validation(*args, identity=BINDING) == records
    assert verify_diagnostic_run(records, *args, BINDING) == {"bootstrap": "completed"}
    tampered = deepcopy(records)
    tampered["bootstrap"]["metrics"]["observed_sharpe"] += 1
    verify_record(tampered["bootstrap"], "bootstrap", identity=BINDING)
    with pytest.raises(ValueError):
        verify_diagnostic_run(tampered, *args, BINDING)
    with pytest.raises(ValueError):
        verify_diagnostic_run({}, *args, BINDING)
    with pytest.raises(ValueError):
        verify_record(records["bootstrap"], "bootstrap", identity=dict(BINDING, evidence_sha256="c" * 64))
    with pytest.raises(ValueError):
        verify_record(records["bootstrap"], "bootstrap", series_sha256="c" * 64)


def test_nonfinite_and_computationally_insufficient_observations_are_distinct(sample, monkeypatch):
    args, _ = sample
    config, equity, trades, initial, annualization = args
    assert run_validation(config, equity.iloc[:4], trades, initial)["bootstrap"]["status"] == "unavailable"
    assert run_validation(config, equity * 0 + 100, trades, initial)["bootstrap"]["status"] == "unavailable"
    assert run_validation({"validation": {"not_supported": {}}}, equity, trades, initial)["not_supported"]["status"] == "inapplicable"
    missing = equity.copy()
    missing.iloc[2] = float("inf")
    assert run_validation(config, missing, trades, initial)["bootstrap"]["status"] == "failed"
    monkeypatch.setattr("backtest.validation.bootstrap_sharpe_ci", lambda *_a, **_k: {"observed_sharpe": 1.})
    assert run_validation(*args, identity=BINDING)["bootstrap"]["status"] == "incomplete"
