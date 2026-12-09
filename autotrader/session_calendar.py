"""Versioned regular-session grids for research dataset verification."""

from importlib.metadata import version

import exchange_calendars as xcals
import pandas as pd

CALENDAR_VERSION = version("exchange-calendars")
RESEARCH_CALENDARS = frozenset(xcals.get_calendar_names(include_aliases=False)) - {"24/5", "us_futures"}
INTERVALS = {"5m": "5min", "15m": "15min", "1H": "1h", "4H": "4h"}


def session_schedule(venue: str, start: str, end: str) -> pd.DataFrame:
    first, limit = pd.Timestamp(start), pd.Timestamp(end)
    calendar = xcals.get_calendar(
        venue, start=first - pd.Timedelta(days=7), end=limit + pd.Timedelta(days=7),
    )
    return calendar.schedule.loc[
        (calendar.schedule.index >= first) & (calendar.schedule.index < limit)
    ]


def expected_bar_index(
    venue: str, interval: str, start: str, end: str, timezone: str,
) -> pd.DatetimeIndex:
    """Return session-date labels or full-width bar starts in [start, end)."""
    schedule = session_schedule(venue, start, end)
    if interval == "1D":
        return pd.DatetimeIndex(schedule.index)
    width = pd.Timedelta(INTERVALS[interval])
    bars = []
    for label, row in schedule.iterrows():
        segments = [(row.open, row.close)]
        if pd.notna(row.break_start):
            segments = [(row.open, row.break_start), (row.break_end, row.close)]
        for left, right in segments:
            starts = pd.date_range(left, right - width, freq=width).tz_convert(timezone)
            if (starts.tz_localize(None).normalize() != label).any():
                raise ValueError("Bar starts must fall on their session date in the declared timezone")
            bars.extend(starts)
    return pd.DatetimeIndex(bars, tz=timezone)
