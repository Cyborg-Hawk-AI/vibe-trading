"""Synthetic acceptance tests for fixed cohorts and causal portfolio execution."""

import random
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from autotrader.config import PipelineConfig
from autotrader.scored_cohort import build_scored_cohort, execution_targets
from autotrader.simulator import simulate_genome
from autotrader.strategy_space import random_genome

CODES = ["AAPL.US", "MSFT.US"]


def frames_for(cohort):
    rng = np.random.default_rng(42)
    frames = {}
    for code in cohort.symbols:
        close = np.exp(np.cumsum(rng.normal(.001, .015, len(cohort.labels)))) * 20
        frames[code] = pd.DataFrame({
            "open": close * .999, "high": close * 1.02, "low": close * .98,
            "close": close, "volume": 10_000.0,
        }, index=cohort.labels)
    return frames


def genome():
    base = random_genome(random.Random(3))
    base.update({key: 0 for key in base if key.startswith("use_")})
    return dict(base, momentum_lookback=12, mom_skip_bars=0, vol_lookback=12,
                dd_breaker_pct=0.10, max_holding_bars=14, rsi_exit=100, max_positions=2)


def evaluate(cohort, frames, genome, cfg):
    return simulate_genome(genome, frames, cfg, "equities", interval=cohort.interval,
                           partition="train", cohort=cohort, keep_run_dir=True)


def artifact(result, name):
    return pd.read_csv(Path(result.run_dir) / "artifacts" / name)


def test_managed_candidates_have_identical_scoring_and_cash_reset(tmp_path, monkeypatch):
    monkeypatch.setattr("autotrader.bootstrap.RUNS_ROOT", tmp_path)
    cfg = PipelineConfig()
    cohort = build_scored_cohort("1D", CODES, cfg)
    frames = frames_for(cohort)
    short = evaluate(cohort, frames, genome(), cfg)
    long = evaluate(cohort, frames, dict(genome(), momentum_lookback=120, regime_ma_period=200), cfg)
    assert short.ok and long.ok, (short.error, long.error)
    assert short.scored_cohort == long.scored_cohort
    assert [(w.start, w.end) for w in short.windows] == [(w.start, w.end) for w in long.windows]
    for result in (short, long):
        audit = artifact(result, "execution-clock.csv")
        assert len(audit) == len(cohort.labels) - cohort.lead
        assert audit.iloc[0]["cash"] == cfg.capital.equities_usd
        assert audit.iloc[0]["open_positions"] == 0
        assert len(artifact(result, "equity.csv")) == len(audit)


@pytest.mark.parametrize("missing", ["symbol", "lead", "score", "exit"])
def test_managed_cohort_rejects_missing_inputs(missing):
    interval = "15m" if missing == "exit" else "1D"
    cohort = build_scored_cohort(interval, CODES, PipelineConfig())
    frames = frames_for(cohort)
    if missing == "symbol":
        del frames[CODES[1]]
    else:
        drop_at = {"lead": 0, "score": cohort.lead, "exit": cohort.exits[0] if cohort.exits else 0}[missing]
        frames[CODES[1]] = frames[CODES[1]].drop(cohort.labels[drop_at])
    with pytest.raises(ValueError, match="universe|execution observation"):
        cohort.require_observations(frames)


def test_prefix_invariant_signals_fills_cash_and_equity(tmp_path, monkeypatch):
    monkeypatch.setattr("autotrader.bootstrap.RUNS_ROOT", tmp_path)
    cfg = PipelineConfig()
    cohort = build_scored_cohort("1D", CODES, cfg)
    frames = frames_for(cohort)
    cutoff = cohort.lead + 25
    revised = {code: frame.copy() for code, frame in frames.items()}
    for frame in revised.values():
        frame.loc[cohort.labels[cutoff]:, ["open", "high", "low", "close"]] *= 1.8
    before = evaluate(cohort, frames, genome(), cfg)
    after = evaluate(cohort, revised, genome(), cfg)
    assert before.ok and after.ok, (before.error, after.error)
    for name in ("execution-clock.csv", "equity.csv", "positions.csv", "scored-signals.csv"):
        left, right = artifact(before, name), artifact(after, name)
        pd.testing.assert_frame_equal(left.iloc[:cutoff - cohort.lead], right.iloc[:cutoff - cohort.lead])
    time = cohort.available[cutoff - 1]
    prefix_fills = []
    for result in (before, after):
        fills = artifact(result, "fills.csv")
        assert "end_of_backtest" not in set(fills.reason)
        prefix_fills.append(fills[pd.to_datetime(fills.timestamp, utc=True) <= time].reset_index(drop=True))
    assert not prefix_fills[0].empty
    pd.testing.assert_frame_equal(*prefix_fills)

    audit = artifact(before, "execution-clock.csv")
    decided = audit.decision_available_at.notna()
    assert decided.any()
    assert (
        pd.to_datetime(audit.loc[decided, "decision_available_at"], utc=True)
        < pd.to_datetime(audit.loc[decided, "open_at"], utc=True)
    ).all()


def test_calendar_exit_and_later_open_rule():
    cohort = build_scored_cohort("15m", CODES, PipelineConfig())
    signals = {code: pd.Series(.3, index=cohort.labels) for code in CODES}
    targets = execution_targets(cohort, signals)
    first_session = cohort.sessions[cohort.lead]
    first = targets.loc[cohort.sessions[cohort.lead:] == first_session]
    assert (first.iloc[:2] == 0).all().all()
    assert (first.iloc[2] == .3).all()
    black_friday = pd.Timestamp("2024-11-29")
    exits = [cohort.opens[i] for i in cohort.exits if cohort.sessions[i] == black_friday]
    assert exits == [pd.Timestamp("2024-11-29T17:45:00Z")]
    assert (targets.loc[exits[0]] == 0).all()
    assert (targets.loc[targets.index.normalize() == "2024-11-29"].iloc[2] == .3).all()
    assert (cohort.labels.take(list(cohort.exits)).isin(targets.index)).all()

    four_hour = build_scored_cohort("4H", CODES, PipelineConfig())
    assert "2024-11-29" in four_hour.zero_bar_sessions
    assert not (four_hour.sessions == black_friday).any()


def test_no_pre_start_state_or_lead_signal_can_enter():
    cohort = build_scored_cohort("1D", CODES, PipelineConfig())
    signals = {code: pd.Series(0.0, index=cohort.labels) for code in CODES}
    for signal in signals.values():
        signal.iloc[:cohort.lead] = 1
    assert (execution_targets(cohort, signals) == 0).all().all()
    short = replace(cohort, lead=2)
    with pytest.raises(ValueError, match="Insufficient authorized lead-in"):
        evaluate(short, frames_for(short), genome(), PipelineConfig())


def test_break_resume_uses_only_completed_observations():
    from autotrader.session_calendar import expected_bar_index

    cohort = build_scored_cohort("15m", CODES, PipelineConfig())
    labels = expected_bar_index("XHKG", "15m", "2024-11-29", "2024-11-30", "Asia/Hong_Kong")
    opens = labels.tz_convert("UTC")
    interrupted = replace(
        cohort, labels=labels, opens=opens, available=opens + pd.Timedelta("15min"),
        sessions=labels.tz_localize(None).normalize(), lead=0, exits=(len(labels) - 1,),
    )
    signal = pd.Series(np.arange(len(labels)) / 100, index=labels)
    targets = execution_targets(interrupted, {code: signal for code in CODES})
    resume = pd.Timestamp("2024-11-29T13:00:00", tz="Asia/Hong_Kong")
    morning_end = pd.Timestamp("2024-11-29T11:45:00", tz="Asia/Hong_Kong")
    assert targets.loc[resume, CODES[0]] == signal.loc[morning_end]
    assert not (targets.index.hour == 12).any()


def test_window_returns_share_fixed_capital_and_include_flat_periods():
    from autotrader.simulator import slice_sessions, slice_windows

    idx = pd.date_range("2025-08-11", periods=4)
    a = pd.Series([100., 110., 120., 120.], index=idx)
    b = pd.Series([100., 120., 130., 130.], index=idx)
    settings = dict(window_bars=1, step_bars=1, skip_bars=0, target_return=.01,
                    max_drawdown=.1, oos_fraction=0., return_capital=100.)
    windows_a, windows_b = slice_windows(a, **settings), slice_windows(b, **settings)
    assert [w.ret for w in windows_a] == [.1, .1, 0.]
    assert [w.ret for w in windows_b] == [.2, .1, 0.]
    sessions = slice_sessions(a, skip_bars=0, session_max_drawdown=.1,
                              oos_fraction=0., return_capital=100.)
    assert [w.ret for w in sessions] == [0., .1, .1, 0.]


def test_actual_early_close_exits_at_last_complete_bar_open(tmp_path):
    from backtest.engines.global_equity import GlobalEquityEngine

    from autotrader.simulator import _run_scored_execution

    full = build_scored_cohort("15m", CODES, PipelineConfig())
    indices = np.flatnonzero(full.sessions == pd.Timestamp("2024-11-29"))
    opens = full.opens.take(indices)
    cohort = replace(
        full, labels=full.labels.take(indices), opens=opens, available=full.available.take(indices),
        sessions=full.sessions.take(indices), lead=0, exits=(len(indices) - 1,),
    )

    class AlwaysLong:
        def generate(self, frames):
            return {code: pd.Series(.4, index=frame.index) for code, frame in frames.items()}

    engine = GlobalEquityEngine({"initial_cash": 1000., "slippage_us": .001}, market="us")
    _run_scored_execution(engine, cohort, frames_for(cohort), AlwaysLong(), tmp_path, 6500)
    fills = pd.read_csv(tmp_path / "artifacts" / "fills.csv")
    assert set(fills.leg) == {"entry", "exit"}
    exits = pd.to_datetime(fills.loc[fills.leg == "exit", "timestamp"], utc=True)
    assert set(exits) == {pd.Timestamp("2024-11-29T17:45:00Z")}
    assert set(fills.loc[fills.leg == "exit", "reason"]) == {"scheduled_session_exit"}
    entries = pd.to_datetime(fills.loc[fills.leg == "entry", "timestamp"], utc=True)
    assert set(entries) == {pd.Timestamp("2024-11-29T15:00:00Z")}
    assert not engine.positions


def test_terminal_mark_does_not_invent_an_exit(tmp_path):
    from backtest.engines.global_equity import GlobalEquityEngine

    from autotrader.simulator import _run_scored_execution

    cohort = build_scored_cohort("1D", CODES, PipelineConfig())

    class AlwaysLong:
        def generate(self, frames):
            return {code: pd.Series(.4, index=frame.index) for code, frame in frames.items()}

    engine = GlobalEquityEngine({"initial_cash": 1000., "slippage_us": .001}, market="us")
    _run_scored_execution(engine, cohort, frames_for(cohort), AlwaysLong(), tmp_path, 252)
    fills = pd.read_csv(tmp_path / "artifacts" / "fills.csv")
    assert engine.positions and engine.equity_snapshots[-1].positions == 2
    assert set(fills.leg) == {"entry"}
    assert not engine.trades


def test_drawdown_uses_preceding_close_and_marks_insolvency():
    from autotrader.simulator import marked_drawdown, slice_sessions

    equity = pd.Series([100., 90., 90., 90., 0., -5.], index=pd.to_datetime([
        "2025-08-11 15:00", "2025-08-12 09:30", "2025-08-12 12:00",
        "2025-08-12 15:00", "2025-08-13 09:30", "2025-08-13 15:00",
    ]))
    windows = slice_sessions(equity, skip_bars=0, session_max_drawdown=.15,
                             oos_fraction=0., return_capital=100.)
    assert [w.max_dd for w in windows] == pytest.approx([0., .10, 1.])
    assert marked_drawdown(equity.iloc[:3], 110.) == pytest.approx(20 / 110)
    assert marked_drawdown(equity, 100.) == 1.


@pytest.mark.parametrize("crypto", [False, True])
@pytest.mark.parametrize("interval", ["1D", "4H", "1H", "15m", "5m"])
def test_open_orders_are_invariant_to_current_bar_future(monkeypatch, crypto, interval):
    from backtest.engines.crypto import CryptoEngine
    from backtest.engines.global_equity import GlobalEquityEngine

    from autotrader.scored_cohort import INTERVALS

    venue_engine = CryptoEngine if crypto else GlobalEquityEngine
    codes = ["BTC-USDT", "ETH-USDT"] if crypto else CODES
    dates = pd.date_range("2025-02-01", periods=4, tz="UTC", freq=INTERVALS.get(interval, "1D"))
    width = pd.Timedelta(INTERVALS.get(interval, "6h"))
    openings = []
    check = venue_engine.can_execute

    def can_execute(self, code, direction, bar):
        assert set(bar.index) == {"open"}
        return check(self, code, direction, bar)

    monkeypatch.setattr(venue_engine, "can_execute", can_execute)
    for future_close in (10., 1.):
        engine = venue_engine({"initial_cash": 1000.})
        raw = pd.DataFrame({"open": 10., "high": 12., "low": 8., "close": 10., "volume": 50.}, index=dates)
        raw.loc[dates[1], ["high", "low", "close", "volume"]] = [40., .1, future_close, 500.]
        frames = dict.fromkeys(codes, raw)
        targets = pd.DataFrame([[.9, 0.], [.9, -.9], [0., 0.], [0., 0.]], index=dates, columns=codes)
        closes = pd.DataFrame({code: raw.close for code in codes})
        engine._execute_bars(dates, frames, closes, targets, codes, liquidate_at_end=False,
                             scheduled_exits=frozenset({dates[2]}), close_times=dates + width)
        openings.append(sorted((t.symbol, t.entry_time, t.entry_price, t.size)
                               for t in engine.trades))
    assert len(openings[0]) == 2
    assert openings[0] == openings[1]


def test_managed_rejects_unaudited_engine_configuration(tmp_path):
    from backtest.engines.global_equity import GlobalEquityEngine
    from autotrader.simulator import _run_scored_execution

    cohort = build_scored_cohort("1D", CODES, PipelineConfig())
    with pytest.raises(ValueError, match="Unsupported managed"):
        _run_scored_execution(GlobalEquityEngine({"leverage": 2.}), cohort, {}, None, tmp_path, 252)


def test_computational_floor_counts_actual_hourly_window():
    cfg = PipelineConfig()
    cfg.gate.window_trading_days = 1000
    with pytest.raises(ValueError, match="Insufficient common scored coverage"):
        build_scored_cohort("1H", CODES, cfg)
