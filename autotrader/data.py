"""Managed acquisition boundary and offline snapshot store.

Preapproved snapshots are stored under ``autotrader/state/data/<snapshot>/``.

Point-in-time integrity: bars are settled historical OHLCV keyed by trade
date; the simulator only ever hands a strategy the slice up to the current
window end, and the engine itself shifts signals one bar (next-bar-open).
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Dict

import pandas as pd

from autotrader.bootstrap import ensure_agent_path, state_dir

logger = logging.getLogger(__name__)

ensure_agent_path()

from backtest.research_access import read_unprotected_parquet, require_unprotected_range  # noqa: E402


def snapshot_dir(name: str) -> Path:
    d = state_dir() / "data" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def snapshot_for_interval(base: str, interval: str) -> str:
    """Snapshot name for a bar interval (1D keeps the bare name, back-compat)."""
    return base if interval == "1D" else f"{base}__{interval}"


def _frame_path(snap: Path, code: str) -> Path:
    # Symbols like BTC-USDT / AAPL.US are filesystem-safe apart from "/".
    return snap / f"{code.replace('/', '_')}.parquet"


def prefetch(
    codes: list[str],
    start_date: str,
    end_date: str,
    *,
    snapshot: str = "default",
    interval: str = "1D",
    source: str = "auto",
    min_bars: int = 60,
) -> dict[str, int]:
    """Refuse the legacy network prefetch entry point."""
    require_unprotected_range(start_date, end_date)
    raise PermissionError("Managed prefetch requires an approved bounded provider and acquisition permit")


def _normalize_daily_index(frame: pd.DataFrame, interval: str) -> pd.DataFrame:
    """Align 1D calendars across providers (OKX 16:00 vs yfinance midnight).

    Mixed timestamps on daily bars inflate the union calendar and trip the
    portfolio drawdown breaker with fake gaps. Normalize to calendar dates.
    """
    if frame is None or frame.empty:
        return frame
    if not isinstance(frame.index, pd.DatetimeIndex):
        frame = frame.copy()
        frame.index = pd.to_datetime(frame.index)
    frame = frame.sort_index()
    if interval == "1D":
        frame = frame.copy()
        frame.index = pd.to_datetime(frame.index).normalize()
        frame = frame[~frame.index.duplicated(keep="last")]
    return frame


def load_snapshot(
    snapshot: str = "default",
    codes: list[str] | None = None,
    *,
    bounds: tuple[str, str] | None = None,
    range_guard=None,
) -> Dict[str, pd.DataFrame]:
    """Load persisted frames whose footer proves that the rows are unprotected."""
    if bounds is not None:
        require_unprotected_range(*bounds)
    snap = snapshot_dir(snapshot)
    out: Dict[str, pd.DataFrame] = {}
    # Infer interval from snapshot name (daemon__1H → 1H; bare → 1D).
    interval = "1D"
    if "__" in snapshot:
        interval = snapshot.rsplit("__", 1)[-1]
    paths = sorted(p for p in snap.glob("*.parquet") if not p.name.startswith("._"))
    want = set(codes) if codes is not None else None
    for path in paths:
        # None of the curated universe symbols contain "/", so the stem is the
        # code verbatim (the "/" -> "_" mapping in _frame_path is identity).
        code = path.stem
        if want is not None and code not in want:
            continue
        frame = read_unprotected_parquet(path, range_guard=range_guard)
        out[code] = _normalize_daily_index(frame, interval)
    if bounds is not None:
        out = restrict_snapshot(out, bounds)
    return out


def restrict_snapshot(
    data_map: Dict[str, pd.DataFrame], bounds: tuple[str, str],
) -> Dict[str, pd.DataFrame]:
    """Apply the same ordered OHLCV input rules at ingestion and simulation."""
    from backtest.runner import _restrict_data_map, _sanitize_data_map

    require_unprotected_range(*bounds)
    restricted = _sanitize_data_map(_restrict_data_map(data_map, *bounds))
    out = {}
    for code, frame in restricted.items():
        if frame.empty:
            continue
        if frame.index.has_duplicates:
            raise ValueError(f"Duplicate market timestamps for {code}")
        columns = [col for col in ("open", "high", "low", "close", "volume") if col in frame]
        out[code] = frame.loc[:, columns].sort_index()
    return out


def describe_snapshot(data_map: Dict[str, pd.DataFrame]) -> dict:
    """Fingerprint the actual restricted observations, including their index."""
    return {
        code: {
            "bars": len(frame),
            "first_bar": str(frame.index[0]),
            "last_bar": str(frame.index[-1]),
            "sha256": hashlib.sha256(
                repr((list(frame.columns), frame.dtypes.astype(str).tolist())).encode()
                + pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes()
            ).hexdigest(),
        }
        for code, frame in sorted(data_map.items())
    }


def write_frames(
    frames: Dict[str, pd.DataFrame], *, snapshot: str
) -> None:
    """Persist externally-constructed frames (used by tests/fixtures)."""
    snap = snapshot_dir(snapshot)
    for code, frame in frames.items():
        frame.to_parquet(_frame_path(snap, code))
