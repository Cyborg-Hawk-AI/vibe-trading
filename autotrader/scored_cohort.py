"""Fixed training cohorts and causal scheduling for managed research."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import pandas as pd

from autotrader.config import PipelineConfig
from autotrader.data import require_unprotected_range
from autotrader.instrument_sessions import instrument_session
from autotrader.journal import digest
from autotrader.session_calendar import INTERVALS, expected_bar_index, session_schedule

# Covers the supported gene space (longest finite lookback 200 + 10 bars).
LEAD_IN_BARS = 210
MIN_SCORED_BARS = 30
MIN_DAYTRADE_SESSIONS = 20


@dataclass(frozen=True)
class ScoredCohort:
    interval: str
    symbols: tuple[str, ...]
    calendar: str
    timezone: str
    bounds: tuple[str, str]
    labels: pd.DatetimeIndex
    opens: pd.DatetimeIndex
    available: pd.DatetimeIndex
    sessions: pd.DatetimeIndex
    lead: int
    exits: tuple[int, ...]
    zero_bar_sessions: tuple[str, ...]

    @cached_property
    def specification(self) -> dict:
        return {
            "version": 2,
            "execution_policy": "strictly_later_open_last_complete_bar_open_exit_v1",
            "interval": self.interval,
            "symbols": self.symbols,
            "calendar": self.calendar,
            "session_timezone": self.timezone,
            "training_bounds": self.bounds,
            "lead_bars": self.lead,
            "scored_bars": len(self.labels) - self.lead,
            "scored_start": self.opens[self.lead].isoformat(),
            "scored_end": self.available[-1].isoformat(),
            "grid_sha256": digest([
                [label.isoformat(), start.isoformat(), end.isoformat()]
                for label, start, end in zip(self.labels, self.opens, self.available, strict=True)
            ]),
            "scheduled_exit_opens": [self.opens[index].isoformat() for index in self.exits],
            "zero_bar_sessions": self.zero_bar_sessions,
            "minimum_coverage": 1.0,
            "terminal_policy": "mark_only",
        }

    @cached_property
    def sha256(self) -> str:
        return digest(self.specification)

    def require_observations(self, frames: dict[str, pd.DataFrame]) -> None:
        if set(frames) != set(self.symbols):
            raise ValueError("Training data differ from the declared cohort universe")
        for symbol, frame in frames.items():
            if not self.labels.equals(frame.index):
                raise ValueError(f"Incomplete common cohort grid or required execution observation for {symbol}")


def build_scored_cohort(interval: str, codes: list[str], cfg: PipelineConfig) -> ScoredCohort:
    bounds = cfg.data.partition_bounds("train")
    require_unprotected_range(*bounds)
    return _build_scored_grid(interval, codes, cfg, bounds)


def _build_scored_grid(interval, codes, cfg, bounds, *, scored_date=None) -> ScoredCohort:
    """Calendar construction only. Reading payloads is governed by the caller."""
    venue, timezone = instrument_session(codes)
    labels = expected_bar_index(venue, interval, *bounds, timezone)
    schedule = session_schedule(venue, *bounds)
    if interval == "1D":
        sessions = labels
        opens = pd.DatetimeIndex(schedule.open)
        available = pd.DatetimeIndex(schedule.close)
    else:
        sessions = labels.tz_localize(None).normalize()
        opens = labels.tz_convert("UTC")
        available = opens + pd.Timedelta(INTERVALS[interval])
    if len(labels) <= LEAD_IN_BARS:
        raise ValueError("Insufficient authorized cohort lead-in")
    # Round up to a whole session so all candidates begin on the same open.
    lead = int(sessions.searchsorted(sessions[LEAD_IN_BARS - 1], side="right"))
    if scored_date is not None:
        lead = int(sessions.searchsorted(pd.Timestamp(scored_date)))
        if lead < LEAD_IN_BARS or lead >= len(labels) or sessions[lead] != pd.Timestamp(scored_date):
            raise ValueError("Release requires sufficient causal lead-in and a scored session start")
    scored = sessions[lead:]
    from autotrader.simulator import bars_per_trading_day

    window_bars = cfg.gate.window_trading_days * bars_per_trading_day(
        interval, "crypto" if venue == "24/7" else "equities",
    )
    minimum = MIN_SCORED_BARS if interval in {"5m", "15m"} else max(MIN_SCORED_BARS, window_bars + 1)
    if len(scored) < minimum or (interval in {"5m", "15m"} and scored.nunique() < MIN_DAYTRADE_SESSIONS):
        raise ValueError("Insufficient common scored coverage")
    exits = ()
    if interval in {"5m", "15m"} and venue != "24/7":
        exits = tuple(lead + i for i in range(len(scored)) if i + 1 == len(scored) or scored[i] != scored[i + 1])
    zero = tuple(session.date().isoformat() for session in schedule.index.difference(sessions))
    return ScoredCohort(interval, tuple(sorted(codes)), venue, timezone, bounds,
                       labels, opens, available, sessions, lead, exits, zero)


def available_signal_offsets(cohort: ScoredCohort) -> np.ndarray:
    previous = cohort.available.searchsorted(cohort.opens[cohort.lead:], side="left") - 1
    eligible = previous >= cohort.lead
    if cohort.exits:
        eligible &= cohort.sessions.take(previous) == cohort.sessions[cohort.lead:]
    eligible[np.asarray(cohort.exits, dtype=int) - cohort.lead] = False
    return np.where(eligible, previous, -1)


def execution_targets(cohort: ScoredCohort, signals: dict[str, pd.Series]) -> pd.DataFrame:
    """At each open use only signals from bars completed strictly before it."""
    if set(signals) != set(cohort.symbols) or any(
        not cohort.labels.equals(signal.index) for signal in signals.values()
    ):
        raise ValueError("Signals must cover the exact cohort grid")
    offsets = available_signal_offsets(cohort)
    raw = pd.DataFrame(signals).clip(-1.0, 1.0).fillna(0.0).iloc[offsets].to_numpy(copy=True)
    raw[offsets == -1] = 0.0
    targets = pd.DataFrame(raw, index=cohort.labels[cohort.lead:], columns=list(signals))
    return targets.div(targets.abs().sum(axis=1).clip(lower=1.0), axis=0)
