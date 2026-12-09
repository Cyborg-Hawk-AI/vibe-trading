"""Offline regression coverage for the Phase 1 research protocol."""

import random
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from autotrader import optimize_loop
from autotrader.config import PipelineConfig
from autotrader.data import describe_snapshot, load_snapshot, write_frames
from autotrader.registry import Registry
from autotrader.simulator import (
    VALIDATION_METHODS,
    SimulationResult,
    rerun_with_validation,
    simulate_genome,
    warmup_bars,
)
from autotrader.strategy_space import bars_per_year_for, random_genome, render_signal_engine
from autotrader.validate_candidate import validate_candidate


@pytest.fixture(autouse=True)
def offline_paths(tmp_path, monkeypatch):
    monkeypatch.setattr("autotrader.bootstrap.STATE_ROOT", tmp_path / "state")
    monkeypatch.setattr("autotrader.bootstrap.RUNS_ROOT", tmp_path / "runs")
    monkeypatch.setenv("AUTOTRADER_LLM_DISABLE", "1")


@pytest.mark.parametrize("timezone", [None, "America/New_York", "UTC"])
def test_partition_boundaries_are_exclusive_on_snapshot_ingestion(data_map, timezone):
    frame = next(iter(data_map.values())).iloc[:4].copy()
    frame.index = pd.DatetimeIndex(
        ["2024-07-01", "2025-09-01", "2026-02-01", "2026-07-01"],
        tz=timezone,
    )
    frame = frame.assign(open=frame.close, high=frame.close, low=frame.close)
    write_frames({"AAPL.US": frame}, snapshot="boundaries")
    cfg = PipelineConfig()
    for position, partition in enumerate(("train", "validation", "holdout")):
        loaded = load_snapshot("boundaries", bounds=cfg.data.partition_bounds(partition))
        pd.testing.assert_index_equal(loaded["AAPL.US"].index, frame.index[[position]])


@pytest.mark.parametrize("overrides", [
    {"typo": {}},
    {"data": {"train_end_date": "2026-07-01"}},
    {"data": {"train_end_date": "2025-08-31"}},
    {"data": {"intervals": ["unknown"]}},
    {"data": {"equity_universe_size": "12"}},
    {"friction": {"equity_slippage": 0.0}},
    {"friction": {"equity_slippage": float("nan")}},
    {"gate": {"window_step_days": 0}},
    {"risk": {"max_positions_bounds": [8, 2]}},
])
def test_invalid_overrides_rejected_at_worker_and_cli_boundaries(overrides):
    with pytest.raises(ValueError):
        PipelineConfig.from_overrides(overrides)
    with pytest.raises(ValueError):
        optimize_loop._init_worker({}, overrides, "equities")


def test_worker_only_retains_training_data_and_truncation_follows_partition(data_map, monkeypatch):
    cfg = PipelineConfig.from_overrides({"data": {"intervals": ["5m", "1D"]}})
    genome = dict(random_genome(random.Random(9)), timeframe=4)
    frame = next(iter(data_map.values())).iloc[:4].copy()
    frame = frame.assign(open=frame.close, high=frame.close, low=frame.close)
    frame.index = pd.DatetimeIndex([
        "2025-08-29 15:45", "2025-08-29 15:50", "2025-08-29 15:55", "2025-09-01 09:30",
    ])
    maps = {"5m": {"AAPL.US": frame}, "1D": data_map}
    monkeypatch.setattr(optimize_loop, "_WORKER_STATE", {})
    optimize_loop._init_worker(maps, {"data": {"intervals": ["5m", "1D"]}}, "equities")
    workers = optimize_loop._WORKER_STATE["data_maps"]
    assert workers["5m"]["AAPL.US"].index.equals(frame.index[:3])
    monkeypatch.setattr(optimize_loop, "_5M_MAX_SESSIONS", 1)
    monkeypatch.setattr("autotrader.simulator.bars_per_trading_day", lambda *_: 2)
    interval, evaluation = optimize_loop._training_data_for_genome(genome, maps, cfg, "equities")
    assert interval == "5m"
    assert evaluation["AAPL.US"].index.equals(frame.index[1:3])

    result = optimize_loop._eval_genome(genome, {"5m": {}, "1D": data_map}, cfg, "equities")
    assert not result.ok and result.interval == "5m"
    assert "No data in train partition" in result.error


def liquid_genome():
    genome = random_genome(random.Random(5))
    genome.update({key: 0 for key in genome if key.startswith("use_")})
    return dict(genome, max_holding_bars=12, min_holding_bars=2, rsi_exit=99,
                dd_breaker_pct=0.10, regime_ma_period=20, trend_ma_period=20,
                momentum_lookback=10, breakout_lookback=10, vol_lookback=10)


@pytest.mark.parametrize("partition", ["train", "validation", "holdout"])
def test_simulation_ranges_and_training_fitness(partition, data_map):
    result = simulate_genome(
        liquid_genome(), data_map, PipelineConfig(), "equities",
        partition=partition, interval="1D", keep_run_dir=True,
    )
    assert result.ok, result.error
    start, end = PipelineConfig().data.partition_bounds(partition)
    curve = pd.read_csv(Path(result.run_dir) / "artifacts/equity.csv", index_col=0)
    assert start <= curve.index.min() <= curve.index.max() < end
    assert all(window.is_oos == (partition != "train") for window in result.windows)
    if partition != "train":
        assert result.fitness() == (-1, -1, -1)
        assert result.train_sharpe is None
    if partition != "validation":
        assert not result.gate_passed


def test_missing_and_insufficient_observations(data_map):
    cfg = PipelineConfig()
    cfg.data.equity_universe_size = 2
    later = {code: df.loc["2025-09-01":] for code, df in data_map.items()}
    write_frames(later, snapshot="later-only")
    with pytest.raises(ValueError, match="No market data available in the training partition"):
        optimize_loop._load_interval_snapshots("later-only", list(data_map), cfg)
    short = {code: df.iloc[:20] for code, df in data_map.items()}
    result = simulate_genome(liquid_genome(), short, cfg, "equities",
                             partition="train", interval="1D")
    assert not result.ok
    assert "Insufficient post-warmup data" in result.error
    assert result.fitness() == (-1, -1, -1)


def test_future_partition_prices_cannot_change_training(data_map):
    cfg = PipelineConfig()
    genome = liquid_genome()
    changed = {}
    for symbol, frame in data_map.items():
        altered = frame.copy()
        dates = ["2025-09-01", "2026-02-01"]
        for scale, start, end in [(0.1, dates[0], dates[1]), (100, dates[1], "2026-07-02")]:
            altered.loc[(altered.index >= start) & (altered.index < end)] *= scale
        changed[symbol] = altered
    kwargs = {"partition": "train", "interval": "1D", "keep_run_dir": True}
    original = simulate_genome(genome, data_map, cfg, "equities", **kwargs)
    perturbed = simulate_genome(genome, changed, cfg, "equities", **kwargs)
    assert original.ok and perturbed.ok
    assert original.trade_count > 0
    assert original.fitness() == perturbed.fitness()
    for name in ("equity.csv", "trades.csv"):
        assert ((Path(original.run_dir) / "artifacts" / name).read_bytes()
                == (Path(perturbed.run_dir) / "artifacts" / name).read_bytes())


@pytest.mark.parametrize("interval", ["1D", "15m"])
def test_training_sharpe_matches_post_warmup_equity_returns(interval):
    n = 650
    rng = np.random.default_rng(100)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0002, 0.01, n)))
    index = pd.date_range("2024-07-01", periods=n, freq="D" if interval == "1D" else "15min")
    frame = pd.DataFrame(
        {"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 100},
        index=index,
    )
    genome = liquid_genome()
    result = simulate_genome(genome, {"BTC-USDT": frame}, PipelineConfig(), "crypto",
                             partition="train", interval=interval, keep_run_dir=True)
    assert result.ok, result.error
    curve = pd.read_csv(Path(result.run_dir) / "artifacts/equity.csv")["equity"]
    values = curve.iloc[warmup_bars(genome):].to_numpy()
    changes = values[1:] / values[:-1] - 1
    assert changes.std(ddof=1) > 0
    expected = changes.mean() / changes.std(ddof=1) * np.sqrt(bars_per_year_for(interval, "crypto"))
    assert result.train_sharpe == pytest.approx(expected, rel=1e-10)


def test_equity_signals_are_prefix_invariant_when_future_bars_are_missing():
    days = pd.date_range("2025-08-01", periods=3, freq="B")
    index = pd.DatetimeIndex([
        day + pd.Timedelta(hours=9, minutes=30 + 5 * bar)
        for day in days for bar in range(78)
    ])
    close = np.linspace(50, 100, len(index))
    frame = pd.DataFrame({"close": close}, index=index)
    params = {"session_eod_flat": 1, "session_bar_minutes": 5, "bars_per_year": 19_656}
    namespace = {}
    exec(render_signal_engine(liquid_genome(), params), namespace)
    engine = namespace["SignalEngine"]()
    full = engine.generate({"AAPL.US": frame, "MSFT.US": frame.iloc[135:]})["AAPL.US"]
    truncated = engine.generate({"AAPL.US": frame.iloc[:150],
                                 "MSFT.US": frame.iloc[135:150]})["AAPL.US"]
    assert full.iloc[:150].gt(0).any()
    pd.testing.assert_series_equal(full.iloc[:150], truncated)


@pytest.mark.parametrize("advanced", [{}, {"monte_carlo": {"error": "insufficient trades"}}])
def test_advanced_validation_fails_closed(monkeypatch, advanced):
    calls = []
    def fake_simulator(*args, **kwargs):
        calls.append(kwargs)
        return SimulationResult({}, "trial", "equities", True, partition="validation",
                                interval="1D", gate_passed=True, validation=advanced)

    monkeypatch.setattr("autotrader.simulator.simulate_genome", fake_simulator)
    with pytest.raises(RuntimeError, match="Advanced validation failed"):
        rerun_with_validation({}, {}, PipelineConfig(), "equities",
                              interval="1D", partition="validation")
    assert len(calls) == 1
    assert calls[0]["advanced_validation"] is True


def test_frozen_validation_uses_supplied_snapshot_and_keeps_history(data_map, tmp_path):
    registry = Registry(tmp_path / "registry.db")
    cfg = PipelineConfig()
    genome = liquid_genome()
    train = simulate_genome(genome, data_map, cfg, "equities", partition="train", interval="1D")
    assert train.ok
    config = {name: cfg.to_dict()[name] for name in ("data", "gate", "friction", "capital")}
    exp = registry.start_experiment("equities", "train", {
        "config": config, "dataset": {"1D": describe_snapshot(data_map)},
    })
    registry.record_trial(exp, 0, train.to_dict(), "seed")
    registry.record_trial(exp, 1, train.to_dict(), "elite")
    board = registry.research_leaderboard("equities")
    assert len(board) == 2 and board[0]["trial_id"] != board[1]["trial_id"]
    candidate = registry.freeze_candidate(board[0]["trial_id"])
    assert candidate == registry.freeze_candidate(board[0]["trial_id"])

    with pytest.raises(RuntimeError, match="Missing validation observations"):
        validate_candidate(registry, candidate, "missing")
    assert registry.validation_leaderboard("equities") == []
    validation = {}
    for code, source in data_map.items():
        frame = source.loc["2025-09-01":"2026-01-31"].copy()
        close = 100 + np.arange(len(frame)) * 0.1 + np.sin(np.arange(len(frame)) / 4)
        validation[code] = frame.assign(open=close, high=close * 1.01, low=close * 0.99, close=close)
    write_frames(validation, snapshot="validation")
    output = validate_candidate(registry, candidate, "validation")
    assert output["metrics"]["genome"] == train.genome
    assert set(output["metrics"]["validation"]) == set(VALIDATION_METHODS)
    assert output["metrics"]["partition"] == "validation"
    assert output["metrics"]["fitness"] == [-1.0, -1.0, -1.0]
    assert len(registry.validation_leaderboard("equities")) == 1
    assert registry.research_leaderboard("equities") == board
    assert registry.gate_passers("equities") == []
    registry.close()


def test_research_prefetch_requests_only_training_dates(monkeypatch):
    requests = []
    monkeypatch.setattr(optimize_loop, "prefetch", lambda *args, **kwargs: requests.append((args, kwargs)))
    cfg = PipelineConfig.from_overrides({"data": {"intervals": ["5m", "1D"]}})
    optimize_loop.prefetch_sleeves(["equities"], cfg)
    assert len(requests) == 2
    assert all(args[1:] == ("2024-07-01", "2025-09-01") for args, _ in requests)


def test_ingestion_discards_provider_rows_past_exclusive_end(data_map, monkeypatch):
    from backtest import runner

    monkeypatch.setattr(runner, "_fetch_auto", lambda *args: data_map)
    result = runner.fetch_data_map(
        {"source": "auto", "codes": list(data_map), "start_date": "2025-09-01",
         "end_date": "2026-02-01", "interval": "1D"},
        strict_dates=True,
    )
    assert set(result.codes) == set(data_map)
    for frame in result.data_map.values():
        assert frame.index.min() >= pd.Timestamp("2025-09-01")
        assert frame.index.max() < pd.Timestamp("2026-02-01")


def test_checkin_payload_excludes_validation_and_legacy_rows():
    from autotrader.checkin import build_cycle_payload

    allowed = {"gid": "training", "partition": "train", "ok": True}
    forbidden = {"gid": "validation", "partition": "validation", "ok": True,
                 "oos_pass_rate": 1}
    legacy = {"gid": "legacy", "ok": True}
    payload = build_cycle_payload("equities", 3, [allowed, forbidden, legacy], {}, [legacy])
    assert [result["gid"] for result in payload["results"]] == ["training"]
    assert [result["gid"] for result in payload["leaderboard_top5"]] == ["training"]
    assert "oos_pass_rate" not in payload["results"][0]


def test_ordinary_validation_cannot_be_recorded_as_success(tmp_path):
    registry = Registry(tmp_path / "registry.db")
    experiment = registry.start_experiment("equities", "validation", {})
    ordinary = SimulationResult(
        {}, "trial", "equities", True, partition="validation", gate_passed=True,
    )
    with pytest.raises(ValueError, match="requires all advanced methods"):
        registry.record_trial(experiment, 0, ordinary.to_dict(), "ordinary")
    assert registry.validation_leaderboard("equities") == []
    registry.close()
