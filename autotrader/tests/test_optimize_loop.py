"""Optimize loop: end-to-end mini evolution on a fixture snapshot."""

import hashlib
import json
import sqlite3

import pytest

from autotrader.config import PipelineConfig
from autotrader.data import load_snapshot, write_frames
from autotrader.registry import Registry
from autotrader.session_calendar import expected_bar_index
from autotrader.tests.test_dataset_manifest import write_test_manifest
from autotrader.optimize_loop import evolve_sleeve


def test_evolve_sleeve_end_to_end(data_map, tmp_path, monkeypatch):
    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", tmp_path / "state")
    monkeypatch.setattr("autotrader.bootstrap.RUNS_ROOT", tmp_path / "runs")
    cfg = PipelineConfig()
    bounds = cfg.data.partition_bounds("train")
    dates = expected_bar_index("XNYS", "1D", *bounds, "America/New_York")
    training = {
        code: frame.loc[dates].assign(
            high=frame[["open", "high", "close"]].max(axis=1),
            low=frame[["open", "low", "close"]].min(axis=1),
        )
        for code, frame in data_map.items()
    }
    write_frames(training, snapshot="pytest_smoke")
    manifest_path, _ = write_test_manifest("pytest_smoke", list(training), bounds)
    loaded = load_snapshot("pytest_smoke", list(data_map))
    assert set(loaded) == set(data_map)

    cfg.data.equity_universe_size = 2  # AAPL.US, MSFT.US head the list
    cfg.capital.equities_usd = 137.0
    cfg.friction.equity_slippage = 0.0012
    cfg.evolution.population_size = 4
    cfg.evolution.generations = 2
    cfg.evolution.elite_keep = 1
    cfg.evolution.llm_proposals_per_gen = 0
    cfg.llm.disabled = True  # offline: never contact Kimi or Bedrock

    registry = Registry(path=tmp_path / "registry.db")
    summary = evolve_sleeve(
        "equities", cfg, registry, snapshot="pytest_smoke", workers=0
    )

    with sqlite3.connect(tmp_path / "registry.db") as conn:
        raw_metadata, = conn.execute(
            "SELECT metadata_json FROM research_experiments WHERE id=?",
            (summary["experiment_id"],),
        ).fetchone()
    entry = json.loads(raw_metadata)["dataset"]["1D"]["AAPL.US"]
    assert entry["manifest"]["sha256"] == hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assert entry["manifest"]["classification"] == "diagnostic"
    assert summary["best_ever"] is not None
    assert summary["leaderboard"], "leaderboard must not be empty"
    best = summary["best_ever"]
    assert best["partition"] == "train"
    assert best["oos_pass_rate"] == 0
    assert summary["gate_passers"] == []
    assert all(not row["gate_passed"] for row in summary["leaderboard"])

    with sqlite3.connect(str(tmp_path / "registry.db")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM research_trials").fetchone()[0] == 8
        assert conn.execute("SELECT COUNT(*) FROM research_generations").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 0

    parallel = evolve_sleeve("equities", cfg, registry, snapshot="pytest_smoke", workers=2)
    assert parallel["experiment_id"] != summary["experiment_id"]
    for branch in (summary, parallel):
        for row in branch["leaderboard"]:
            for key in ("experiment_id", "trial_id", "run_dir", "trades_csv"):
                row.pop(key)
    assert parallel["leaderboard"] == summary["leaderboard"]
    registry.close()


def test_registry_leaderboard_ordering(tmp_path):
    from autotrader.simulator import SimulationResult

    registry = Registry(path=tmp_path / "reg.db")
    for gid, oos in (("aaa", 0.1), ("bbb", 0.9)):
        genome = {"x": 1}
        registry.record_strategy(gid, "equities", 0, genome, "seed")
        r = SimulationResult(genome=genome, gid=gid, sleeve="equities", ok=True)
        r.oos_pass_rate = oos
        registry.record_result(r, 0)
    board = registry.leaderboard("equities")
    assert [row["gid"] for row in board] == ["bbb", "aaa"]
    assert registry.research_leaderboard("equities") == []
    assert registry.validation_leaderboard("equities") == []
    with pytest.raises(ValueError, match="successful training trial"):
        registry.freeze_candidate(1)
    registry.close()


def test_multi_interval_optimizer_never_ranks_across_populations(tmp_path, monkeypatch):
    from autotrader.data import snapshot_for_interval
    from autotrader.scored_cohort import build_scored_cohort
    from autotrader.strategy_space import TIMEFRAMES
    from autotrader.tests.test_scored_cohort import CODES, frames_for

    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", tmp_path / "state")
    monkeypatch.setattr("autotrader.bootstrap.RUNS_ROOT", tmp_path / "runs")
    cfg = PipelineConfig()
    cfg.llm.disabled = True
    cfg.data.equity_universe_size = 2
    cfg.data.intervals = ("1D", "4H")
    cfg.evolution.population_size = 3
    cfg.evolution.generations = 1
    for interval in cfg.data.intervals:
        cohort = build_scored_cohort(interval, CODES, cfg)
        snapshot = snapshot_for_interval("multi", interval)
        write_frames(frames_for(cohort), snapshot=snapshot)
        write_test_manifest(snapshot, CODES, cohort.bounds, interval=interval)
    registry = Registry(tmp_path / "registry.db")
    summary = evolve_sleeve("equities", cfg, registry, snapshot="multi")
    assert summary["best_ever"] is None and summary["leaderboard"] == []
    assert set(summary["cohorts"]) == {"1D", "4H"}
    for interval, result in summary["cohorts"].items():
        assert len(result["leaderboard"]) == 3
        assert {row["interval"] for row in result["leaderboard"]} == {interval}
        assert {row["genome"]["timeframe"] for row in result["leaderboard"]} == {TIMEFRAMES.index(interval)}
    assert len({row["interval"] for row in registry.research_leaderboard("equities")}) == 1
    shared_path = tmp_path / "shared.json"
    registry.export_json(shared_path)
    boards = json.loads(shared_path.read_text())["training_cohort_leaderboards"]
    assert {board["interval"] for board in boards} == {"1D", "4H"}
    for board in boards:
        assert {row["interval"] for row in board["leaderboard"]} == {board["interval"]}
    registry.close()
