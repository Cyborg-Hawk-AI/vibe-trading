"""Synthetic, offline checks for the temporary Phase 1B boundaries."""

import json

import pandas as pd
import pyarrow.parquet as pq
import pytest

from autotrader.tests.managed_fixture import bind, managed_metadata

from autotrader import data, paper_trader, simulator, validate_candidate
from autotrader.config import PipelineConfig
from autotrader.registry import Registry


def unexpected(*args, **kwargs):
    pytest.fail("Denied request crossed the read or execution boundary")


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", tmp_path / "state")


@pytest.mark.parametrize("date", ["2025-09-01", "2026-02-01", "2026-06-30"])
@pytest.mark.parametrize("bounds", [None, ("2024-07-01", "2025-09-01")])
def test_snapshot_footer_denies_mixed_shard_before_row_read(monkeypatch, date, bounds):
    bars = pd.DataFrame({"close": [1.0, 2.0]}, index=pd.to_datetime(["2025-08-31", date]))
    data.write_frames({"AAPL.US": bars}, snapshot="neutral_name")
    monkeypatch.setattr(pq.ParquetFile, "read", unexpected)
    with pytest.raises(PermissionError, match="Protected validation"):
        data.load_snapshot("neutral_name", bounds=bounds)


def test_snapshot_missing_statistics_fails_before_row_read(monkeypatch):
    bars = pd.DataFrame({"close": [1.0]}, index=pd.to_datetime(["2025-08-31"]))
    path = data.snapshot_dir("unknown") / "AAPL.US.parquet"
    bars.to_parquet(path, write_statistics=False)
    monkeypatch.setattr(pq.ParquetFile, "read", unexpected)
    with pytest.raises(PermissionError, match="timestamp bounds"):
        data.load_snapshot("unknown")


@pytest.mark.parametrize("start,end", [
    ("2025-08-31", "2025-09-02"),
    ("2026-02-01", "2026-02-02"),
    ("2026-06-30", "2026-07-02"),
])
def test_explicit_protected_read_denied_before_snapshot_io(monkeypatch, start, end):
    monkeypatch.setattr(data, "snapshot_dir", unexpected)
    with pytest.raises(PermissionError, match="Protected validation"):
        data.load_snapshot("whatever", bounds=(start, end))
    with pytest.raises(PermissionError, match="Protected validation"):
        data.prefetch(["AAPL.US"], start, end)
    monkeypatch.setattr(simulator, "restrict_snapshot", unexpected)
    with pytest.raises(PermissionError, match="Protected validation"):
        simulator.simulate_genome({}, {}, PipelineConfig(), "equities", partition="paper",
                                  interval="1D", paper_window=(start, end))


def test_standalone_paper_rejects_protected_padding_before_load(monkeypatch):
    class FixedDate(paper_trader.dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 7, 2)

    monkeypatch.setattr(paper_trader.dt, "date", FixedDate)
    monkeypatch.setattr(paper_trader, "warmup_bars", lambda *args: 30)
    monkeypatch.setattr(paper_trader, "load_snapshot", unexpected)
    monkeypatch.setattr(paper_trader, "prefetch", unexpected)
    with pytest.raises(PermissionError, match="Protected validation"):
        paper_trader.load_paper_data_map({}, PipelineConfig(), ["AAPL.US"])


def test_validation_refuses_before_lookup_or_read(monkeypatch):
    monkeypatch.setattr(validate_candidate, "load_snapshot", unexpected, raising=False)
    with pytest.raises(PermissionError, match="Protected validation"):
        validate_candidate.validate_candidate(None, "fixture", "anything")


def test_shared_export_strips_legacy_validation_and_unshared_attributes(tmp_path, monkeypatch):
    registry = Registry(tmp_path / "registry.sqlite")
    sample = simulator.SimulationResult({}, "legacy-evidence", "equities", True)
    registry.record_strategy(sample.gid, sample.sleeve, 0, {}, "seed")
    registry.record_result(sample, 0)
    registry.record_generation("equities", 0, sample.gid, (1, 1, 1), {}, "legacy-memo")

    train = registry.start_experiment("equities", "train", managed_metadata())
    record = simulator.SimulationResult({}, "training-evidence", "equities", True)
    record.run_dir = "/internal/path"
    attempt, = registry.journal.prepare_generation(train, 0, [({}, "seed", None, "1D")], 1)
    registry.journal.dispatch(attempt)
    registry.journal.submitted(attempt)
    registry.record_attempt_result(attempt, bind(record.to_dict()))
    registry.record_research_generation(train, 0, record.gid, {}, "training-memo")
    valid = "historical-validation"
    with registry._conn:
        registry._conn.execute("INSERT INTO research_experiments VALUES (?,?,?,?,?)",
                               (valid, "equities", "validation", "{}", 0))
    record.partition = "validation"
    record.gid = "private-evidence"
    record.validation = {method: {"value": 1} for method in simulator.VALIDATION_METHODS}
    with pytest.raises(ValueError, match="Successful validation"):
        registry.record_trial(valid, 0, record.to_dict(), "fixture")
    # Preserve the archival-export contract using a legacy row as it existed on disk.
    with registry._conn:
        registry._conn.execute(
            "INSERT INTO research_trials VALUES (NULL,?,?,?,?,?,?,?,?,?,?)",
            (valid, 0, record.gid, "fixture", None, 1, 0, 0, 0, json.dumps(record.to_dict())),
        )
        registry._conn.execute("INSERT INTO research_generations VALUES (?,?,?,?,?)",
                               (valid, 0, record.gid, "{}", "private-memo"))

    target = tmp_path / "shared.json"
    assert registry.leaderboard("equities")[0]["gid"] == "legacy-evidence"
    assert registry.validation_leaderboard("equities")[0]["gid"] == "private-evidence"
    for query in ("leaderboard", "validation_leaderboard"):
        monkeypatch.setattr(registry, query, unexpected)
    registry.export_json(target)
    raw = target.read_text()
    payload = json.loads(raw)
    assert payload["leaderboards"] == payload["training_leaderboards"]
    assert payload["generations"] == [
        {"sleeve": "equities", "experiment_id": train, "generation": 0, "best_gid": "training-evidence"},
    ]
    assert payload["training_leaderboards"]["equities"][0]["partition"] == "train"
    for value in ("legacy-evidence", "private-evidence", "memo", "validation_leaderboards", "/internal/path"):
        assert value not in raw
    registry.close()


def test_strict_agent_runner_never_acquires_protected_dates(monkeypatch):
    from backtest import runner

    monkeypatch.setattr(runner, "_fetch_auto", unexpected)
    with pytest.raises(PermissionError, match="Protected validation"):
        runner.fetch_data_map({
            "source": "auto", "codes": ["AAPL.US"], "start_date": "2026-02-01", "end_date": "2026-02-02",
        }, strict_dates=True)



def test_strict_research_provider_cannot_fall_back_to_unbounded_local_reader(monkeypatch):
    from types import SimpleNamespace

    from backtest import runner

    monkeypatch.setattr(runner, "resolve_loader", lambda *args: SimpleNamespace(name="local", fetch=unexpected))
    config = {"codes": ["AAPL.US"], "start_date": "2024-07-01", "end_date": "2025-09-01"}
    for source in ("auto", "local"):
        with pytest.raises(PermissionError, match="bounded provider"):
            runner.fetch_data_map(dict(config, source=source), strict_dates=True)


def test_legacy_bulk_transfer_is_suspended_before_cloud_session(monkeypatch):
    from autotrader.scripts import aws_burst

    monkeypatch.setattr(aws_burst, "_session", unexpected)
    with pytest.raises(PermissionError, match="Bulk research snapshot upload"):
        aws_burst.push()
    with pytest.raises(PermissionError, match="Remote research execution"):
        aws_burst.launch("fixture", 1, 1, 1, 1)
    with pytest.raises(PermissionError, match="Raw registry import"):
        aws_burst.merge("fixture")
