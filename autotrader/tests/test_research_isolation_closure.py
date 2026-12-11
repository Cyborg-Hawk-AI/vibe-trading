"""Synthetic tests of research isolation closure (Workstream B)."""

import json

import pandas as pd
import pytest

from autotrader.candidate_identity import is_managed_trial
from autotrader.journal import digest
from autotrader.registry import Registry
from autotrader.simulator import SimulationResult
from backtest import research_access
from backtest.loaders import registry as loader_registry


def _frame(start, periods=5):
    index = pd.date_range(start, periods=periods, freq="D")
    return pd.DataFrame({"open": 1., "high": 1., "low": 1., "close": 1., "volume": 1.}, index=index)


@pytest.fixture
def synthetic_loader(monkeypatch):
    calls = []

    class SyntheticLoader:
        name = "synthetic_boundary_fixture"

        def __init__(self, payload=None):
            self.payload = payload

        def is_available(self):
            return True

        def fetch(self, codes, start_date, end_date, fields=None, interval="1D"):
            calls.append((start_date, end_date))
            return {code: SyntheticLoader.payload_for(start_date) for code in codes}

        @staticmethod
        def payload_for(start_date):
            return _frame(start_date or "2026-01-05")

    monkeypatch.setitem(loader_registry.LOADER_REGISTRY, SyntheticLoader.name, SyntheticLoader)
    loader_registry.register(SyntheticLoader)
    return SyntheticLoader, calls


def test_registered_loader_refuses_protected_request_before_provider_call(synthetic_loader):
    loader, calls = synthetic_loader
    with pytest.raises(PermissionError, match="Protected"):
        loader().fetch(["SYN.US"], "2025-08-01", "2025-09-01")  # inclusive end touches the boundary
    with pytest.raises(PermissionError, match="Protected"):
        loader().fetch(["SYN.US"], start_date="2026-01-01", end_date="2026-02-01")
    assert calls == []
    assert set(loader().fetch(["SYN.US"], "2024-01-02", "2024-03-01")) == {"SYN.US"}
    assert set(loader().fetch(["SYN.US"], "2026-07-01", "2026-08-01")) == {"SYN.US"}


@pytest.mark.parametrize("start, end", [("", ""), (None, None), ("2024-01-02", ""),
                                        ("2024-01-02", None), (None, "2026-08-01"), ("2026-08-01", "2024-01-02")])
def test_omitted_or_unbounded_dates_are_refused_before_any_provider_call(synthetic_loader, start, end):
    loader, calls = synthetic_loader
    research_access.require_unprotected_request("", "2024-03-01")  # unbounded past ending before protection
    with pytest.raises(PermissionError, match="Protected"):
        loader().fetch(["SYN.US"], start, end)
    assert calls == []


def test_omitted_end_after_protected_window_is_permitted(synthetic_loader):
    loader, calls = synthetic_loader
    assert set(loader().fetch(["SYN.US"], "2026-07-01", None)) == {"SYN.US"}
    with pytest.raises(PermissionError, match="cannot be verified"):
        loader().fetch(["SYN.US"], "not-a-date", "2024-01-02")
    assert calls == [("2026-07-01", None)]


def test_registered_loader_refuses_protected_rows_as_a_second_layer(synthetic_loader, monkeypatch):
    loader, calls = synthetic_loader
    monkeypatch.setattr(loader, "payload_for", staticmethod(lambda start: _frame("2025-12-01")))
    with pytest.raises(PermissionError, match="Protected"):
        loader().fetch(["SYN.US"], "2024-01-02", "2024-03-01")  # provider over-returns protected rows
    assert calls == [("2024-01-02", "2024-03-01")]
    tz_aware = {"SYN.US": _frame("2025-12-01").tz_localize("America/New_York")}
    with pytest.raises(PermissionError):
        research_access.require_unprotected_frames(tz_aware)
    with pytest.raises(PermissionError, match="cannot be verified"):
        research_access.require_unprotected_frames({"SYN.US": pd.DataFrame({"close": [1.]}, index=["not-a-date"])})


def test_runner_enforces_boundary_without_strict_dates(synthetic_loader):
    from backtest.runner import fetch_data_map

    loader, _ = synthetic_loader
    config = {"source": loader.name, "codes": ["SYN.US"], "start_date": "2025-10-01", "end_date": "2025-11-01"}
    with pytest.raises(PermissionError, match="Protected"):
        fetch_data_map(config, strict_dates=False)


def test_every_registered_provider_loader_is_guarded():
    loader_registry._ensure_registered()
    assert loader_registry.LOADER_REGISTRY
    unguarded = [name for name, cls in loader_registry.LOADER_REGISTRY.items()
                 if not getattr(cls.fetch, "__protected_boundary__", False)]
    assert unguarded == []


def _managed_experiment(registry):
    cohort = {"interval": "1D", "scored_start": "2024-01-02", "scored_end": "2024-06-28", "scored_bars": 120}
    exp = registry.start_experiment("equities", "train", {"scored_cohort": cohort})
    expected = {key: cohort[key] for key in ("scored_start", "scored_end", "scored_bars")}
    expected["sha256"] = digest(cohort)
    attempt, = registry.journal.prepare_generation(exp, 0, [({}, "seed", None, "1D")], 1)
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    result = SimulationResult({}, "managed", "equities", True, scored_cohort=expected,
                              execution_evidence={"version": 2, "status": "completed", "sha256": "a" * 64})
    registry.record_attempt_result(attempt, result.to_dict())
    return exp, cohort


def _legacy_experiment(registry):
    exp = registry.start_experiment("equities", "train", {})
    attempt, = registry.journal.prepare_generation(exp, 0, [({}, "seed", None, "1D")], 1)
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    legacy = SimulationResult({}, "legacy-uncohorted", "equities", True, total_return=9.9)
    registry.record_attempt_result(attempt, legacy.to_dict())
    return exp


def test_legacy_uncohorted_outputs_cannot_displace_managed_ranking_or_be_frozen(tmp_path):
    registry = Registry(tmp_path / "isolation.db")
    managed, cohort = _managed_experiment(registry)
    legacy = _legacy_experiment(registry)  # created later and scored "better"
    board = registry.research_leaderboard("equities")
    assert [row["gid"] for row in board] == ["managed"] and board[0]["managed"] is True
    legacy_board = registry.research_leaderboard("equities", experiment_id=legacy)
    assert [row["managed"] for row in legacy_board] == [False]
    legacy_row = legacy_board[0]
    assert not is_managed_trial(legacy_row, {"scored_cohort": cohort})
    assert not is_managed_trial(dict(legacy_row, execution_evidence=None), {})
    target = tmp_path / "export.json"
    registry.export_json(target)
    exported = json.loads(target.read_text())["training_leaderboards"]["equities"]
    assert [(row["gid"], row["managed"]) for row in exported] == [("managed", True)]
    assert managed != legacy
    registry.close()


def test_uncohorted_result_cannot_enter_managed_experiment(tmp_path):
    registry = Registry(tmp_path / "mixed.db")
    managed, _ = _managed_experiment(registry)
    attempt, = registry.journal.prepare_generation(managed, 1, [({}, "seed", None, "1D")], 1)
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    with pytest.raises(ValueError, match="predeclared scored cohort"):
        registry.record_attempt_result(attempt, SimulationResult({}, "legacy", "equities", True).to_dict())
    registry.close()


def test_legacy_frozen_candidate_refused_by_identity(tmp_path):
    from autotrader.candidate_identity import freeze_candidate

    registry = Registry(tmp_path / "freeze.db")
    legacy = _legacy_experiment(registry)
    trial = registry.research_leaderboard("equities", experiment_id=legacy)[0]["trial_id"]
    with pytest.raises((ValueError, KeyError)):
        freeze_candidate(registry, trial)
    registry.close()


def test_historical_heuristic_gate_flags_confer_no_authority(tmp_path):
    registry = Registry(tmp_path / "legacy-results.db")
    registry.record_strategy("historical", "equities", 0, {}, "seed")
    with registry._conn:
        registry._conn.execute(
            "INSERT INTO results (gid, sleeve, generation, ok, gate_passed, oos_pass_rate, created_at) "
            "VALUES ('historical','equities',0,1,1,0.9,0)")
    assert registry.leaderboard("equities")[0]["gate_passed"] == 1  # retained, not deleted
    assert registry.gate_passers("equities") == []
    registry.close()


def test_legacy_evidence_is_excluded_even_when_no_managed_experiment_exists(tmp_path):
    registry = Registry(tmp_path / "legacy-only.db")
    legacy = _legacy_experiment(registry)
    assert registry.research_leaderboard("equities") == []
    target = tmp_path / "export.json"
    registry.export_json(target)
    assert json.loads(target.read_text())["training_leaderboards"]["equities"] == []
    trial = registry.research_leaderboard("equities", experiment_id=legacy)[0]
    assert trial["managed"] is False  # retained for audit only
    with pytest.raises(ValueError, match="cohort-bound managed"):
        registry.freeze_candidate(trial["trial_id"])
    registry.close()
