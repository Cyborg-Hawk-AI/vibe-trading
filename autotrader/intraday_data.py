"""Legacy intraday networking is closed; local tape reads remain diagnostic."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import pandas as pd

from autotrader.bootstrap import ensure_agent_path
from autotrader.data import snapshot_dir, snapshot_for_interval

ensure_agent_path()

from backtest.research_access import read_unprotected_parquet  # noqa: E402

logger = logging.getLogger("autotrader.intraday")

SNAPSHOT_BASE = "daytrade"
INTRADAY_INTERVALS = ("5m", "15m")
_INTERVAL_MINUTES = {"5m": 5, "15m": 15}
_OHLCV_AGG = {"open": "first", "high": "max", "low": "min",
              "close": "last", "volume": "sum"}

TAPE_ROOT = Path(__file__).resolve().parents[1] / "livetrader" / "state" / "tape"


def _merge_save(snap: Path, code: str, frame: pd.DataFrame) -> int:
    """Merge new bars into the persisted frame (dedupe by timestamp)."""
    if frame is None or frame.empty:
        return 0
    path = snap / f"{code.replace('/', '_')}.parquet"
    if path.exists():
        try:
            old = read_unprotected_parquet(path)
            frame = pd.concat([old, frame])
        except PermissionError:
            raise
        except (ValueError, OSError) as exc:
            raise RuntimeError(f"Cannot safely merge snapshot {path.name}") from exc
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    frame.to_parquet(path)
    return len(frame)


def _write_manifest(snap: Path, interval: str) -> None:
    manifest = {
        "interval": interval,
        "updated": f"{pd.Timestamp.now():%Y-%m-%d %H:%M:%S}",
        "symbols": sorted(p.stem for p in snap.glob("*.parquet")
                          if not p.name.startswith("._")),
    }
    (snap / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Legacy provider entry points
# ---------------------------------------------------------------------------

def backfill_equities(
    codes: list[str] | None = None,
    intervals: tuple[str, ...] = INTRADAY_INTERVALS,
    *,
    period: str = "60d",
    chunk: int = 40,
) -> dict[str, int]:
    raise PermissionError("Managed intraday acquisition requires an approved bounded provider and permit")


def _okx_history(inst_id: str, start_ts: int, end_ts: int, bar: str) -> pd.DataFrame | None:
    raise PermissionError("Managed intraday acquisition requires an approved bounded provider and permit")


def backfill_crypto(
    codes: list[str] | None = None,
    intervals: tuple[str, ...] = INTRADAY_INTERVALS,
    *,
    days: int = 60,
) -> dict[str, int]:
    raise PermissionError("Managed intraday acquisition requires an approved bounded provider and permit")


def _tape_code(symbol: str) -> str | None:
    """Map a livetrader tape symbol to a snapshot code (None = skip)."""
    if symbol.endswith("-USDT"):
        return symbol
    if symbol.isalpha() and symbol.isupper():
        return f"{symbol}.US"
    return None


def ingest_live_tape(
    tape_root: Path | None = None,
    intervals: tuple[str, ...] = INTRADAY_INTERVALS,
) -> int:
    """Resample recorded 1m session tapes into the daytrade snapshots.

    Processed date directories get a ``.ingested`` marker so ingest stays
    idempotent and cheap to call at the top of every daytrade cycle.
    """
    root = tape_root or TAPE_ROOT
    if not root.exists():
        return 0
    ingested = 0
    for day_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        marker = day_dir / ".ingested"
        if marker.exists():
            continue
        for path in sorted(day_dir.glob("*.parquet")):
            if path.name.startswith("._"):
                continue
            code = _tape_code(path.stem)
            if code is None:
                continue
            try:
                bars = read_unprotected_parquet(
                    path, session_timezone="UTC" if code.endswith("-USDT") else "America/New_York",
                )
            except PermissionError:
                raise
            except (ValueError, OSError) as exc:
                raise RuntimeError(f"Cannot safely ingest tape {path.name}") from exc
            if bars.empty or "close" not in bars.columns:
                continue
            idx = pd.DatetimeIndex(bars.index)
            if idx.tz is None:
                idx = idx.tz_localize("UTC")
            # Equities sessions live in ET; crypto sessions in UTC.
            tz = "UTC" if code.endswith("-USDT") else "America/New_York"
            bars = bars.copy()
            bars.index = idx.tz_convert(tz).tz_localize(None)
            for interval in intervals:
                snap = snapshot_dir(snapshot_for_interval(SNAPSHOT_BASE, interval))
                res = (
                    bars.resample(f"{_INTERVAL_MINUTES[interval]}min")
                    .agg(_OHLCV_AGG)
                    .dropna(subset=["close"])
                )
                _merge_save(snap, code, res)
            ingested += 1
        marker.write_text(f"{pd.Timestamp.now():%Y-%m-%d %H:%M:%S}\n", encoding="utf-8")
    if ingested:
        for interval in intervals:
            _write_manifest(
                snapshot_dir(snapshot_for_interval(SNAPSHOT_BASE, interval)), interval
            )
        logger.info("tape ingest: %d symbol-sessions merged", ingested)
    return ingested


def refresh_recent(days: int = 5) -> None:
    """Cheap incremental refresh: last few days of bars + any new tape."""
    backfill_equities(period=f"{days}d")
    backfill_crypto(days=days)
    ingest_live_tape()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the intraday daytrade snapshot library")
    parser.add_argument("--days", type=int, default=60, help="crypto lookback days")
    parser.add_argument("--period", default="60d", help="yfinance period (max 60d)")
    parser.add_argument("--tape-only", action="store_true")
    parser.add_argument("--skip-crypto", action="store_true")
    parser.add_argument("--skip-equities", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    if not args.tape_only:
        if not args.skip_equities:
            print("equities:", backfill_equities(period=args.period))
        if not args.skip_crypto:
            print("crypto:", backfill_crypto(days=args.days))
    print("tape sessions ingested:", ingest_live_tape())
    return 0


if __name__ == "__main__":
    sys.exit(main())
