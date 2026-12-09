"""Optimize loop: end-to-end mini evolution on a fixture snapshot."""

import sqlite3

import pytest

from autotrader.config import PipelineConfig
from autotrader.data import load_snapshot, write_frames
from autotrader.optimize_loop import evolve_sleeve
from autotrader.registry import Registry


def test_evolve_sleeve_end_to_end(data_map, tmp_path, monkeypatch):
    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", tmp_path / "state")
    monkeypatch.setattr("autotrader.bootstrap.RUNS_ROOT", tmp_path / "runs")
    # Fixture symbols must be members of the configured universe slice.
    training = {code: frame.loc[frame.index < "2025-09-01"] for code, frame in data_map.items()}
    write_frames(training, snapshot="pytest_smoke")
    loaded = load_snapshot("pytest_smoke", list(data_map))
    assert set(loaded) == set(data_map)

    cfg = PipelineConfig()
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
