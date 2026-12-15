"""Temporary read boundary for Phase 1 research datasets."""

import hashlib
import io
import json
from pathlib import Path

import pandas as pd

PROTECTED_DATA_DISABLED = "Protected validation and historical diagnostic data are unavailable during Batch 1."
PROTECTED_START = "2025-09-01"
PROTECTED_END = "2026-07-01"


def _overlaps_protected(first: pd.Timestamp, last: pd.Timestamp, *, inclusive_end: bool) -> bool:
    if pd.isna(first) or pd.isna(last) or last < first:
        raise ValueError("Invalid research data bounds")
    start = pd.Timestamp(PROTECTED_START, tz=first.tz)
    end = pd.Timestamp(PROTECTED_END, tz=first.tz)
    touches_start = last >= start if inclusive_end else last > start
    return first < end and touches_start


def require_unprotected_range(start: str | pd.Timestamp, end: str | pd.Timestamp) -> None:
    """Refuse requests whose exclusive date range overlaps protected data."""
    first, last = pd.Timestamp(start), pd.Timestamp(end)
    if pd.isna(first) or pd.isna(last) or first.tz != last.tz or first >= last:
        raise ValueError("Invalid research data bounds")
    if _overlaps_protected(first, last, inclusive_end=False):
        raise PermissionError(PROTECTED_DATA_DISABLED)


def require_unprotected_request(start_date, end_date) -> None:
    """Refuse a provider request whose inclusive calendar dates touch protected data.

    Applies to every registered loader regardless of any caller ``strict_dates`` flag,
    before the provider is called. An omitted start is unbounded in the past and an
    omitted end is unbounded in the future, so a request that could reach protected
    dates is refused before acquisition. Unverifiable bounds are refused.
    """
    def bound(value, missing):
        if value is None or (isinstance(value, str) and not value.strip()):
            return missing
        try:
            stamp = pd.Timestamp(str(value))
        except (TypeError, ValueError) as exc:
            raise PermissionError("Request dates cannot be verified against protected data") from exc
        if pd.isna(stamp):
            raise PermissionError("Request dates cannot be verified against protected data")
        return stamp.tz_localize(None) if stamp.tz else stamp

    first = bound(start_date, pd.Timestamp.min)
    last = bound(end_date, pd.Timestamp.max)
    # A reversed range is checked over the span it names; the loader's own validation
    # still rejects it. Either way no protected date reaches the provider.
    first, last = min(first, last), max(first, last)
    if first < pd.Timestamp(PROTECTED_END) and last >= pd.Timestamp(PROTECTED_START):
        raise PermissionError(PROTECTED_DATA_DISABLED)


def require_unprotected_frames(data):
    """Refuse retrieved observations inside the protected window before any caller can use them."""
    if not isinstance(data, dict):
        return data
    start, end = pd.Timestamp(PROTECTED_START), pd.Timestamp(PROTECTED_END)
    for frame in data.values():
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            continue
        try:
            index = pd.DatetimeIndex(frame.index)
        except (TypeError, ValueError) as exc:
            raise PermissionError("Observation dates cannot be verified against protected data") from exc
        if index.tz is not None:
            index = index.tz_localize(None)
        if ((index >= start) & (index < end)).any():
            raise PermissionError(PROTECTED_DATA_DISABLED)
    return data


def read_unprotected_parquet(
    path: Path, *, session_timezone: str | None = None, expected_sha256: str | None = None, range_guard=None,
) -> pd.DataFrame:
    """Verify timestamp bounds using footer metadata before reading any rows."""
    import pyarrow.parquet as pq

    with path.open("rb") as source, pq.ParquetFile(source) as parquet:
        _require_unprotected_footer(parquet, session_timezone, range_guard)
        if expected_sha256 is None:
            return parquet.read().to_pandas()
        source.seek(0)
        contents = source.read()
    if hashlib.sha256(contents).hexdigest() != expected_sha256:
        raise ValueError(f"Snapshot content hash mismatch for {path.name}")
    # Decode the verified bytes so the file cannot change between hashing and decode.
    with pq.ParquetFile(io.BytesIO(contents)) as verified:
        _require_unprotected_footer(verified, session_timezone, range_guard)
        return verified.read().to_pandas()


def _require_unprotected_footer(parquet, session_timezone: str | None, range_guard=None) -> None:
    import pyarrow as pa

    metadata = parquet.schema_arrow.metadata or {}
    index = json.loads(metadata.get(b"pandas", b"{}")).get("index_columns", [])
    if len(index) != 1 or not isinstance(index[0], str):
        raise PermissionError("Snapshot requires a physical timestamp index")
    field = parquet.schema_arrow.field(index[0])
    if not pa.types.is_timestamp(field.type):
        raise PermissionError("Snapshot requires a physical timestamp index")
    column = parquet.schema.names.index(index[0])
    for group in range(parquet.num_row_groups):
        rows = parquet.metadata.row_group(group)
        if rows.num_rows == 0:
            continue
        stats = rows.column(column).statistics
        if stats is None or not stats.has_min_max or stats.null_count != 0:
            raise PermissionError("Snapshot lacks complete timestamp bounds")
        first, last = pd.Timestamp(stats.min), pd.Timestamp(stats.max)
        if field.type.tz:
            first, last = first.tz_convert(field.type.tz), last.tz_convert(field.type.tz)
        ranges = [(first, last)]
        if first.tz is not None:
            ranges.append((first.tz_convert("UTC"), last.tz_convert("UTC")))
        if session_timezone is not None:
            utc_first, utc_last = ranges[-1]
            if utc_first.tz is None:
                utc_first, utc_last = utc_first.tz_localize("UTC"), utc_last.tz_localize("UTC")
            ranges.append((utc_first.tz_convert(session_timezone), utc_last.tz_convert(session_timezone)))
        if any(_overlaps_protected(lo, hi, inclusive_end=True) for lo, hi in ranges):
            raise PermissionError(PROTECTED_DATA_DISABLED)
        if range_guard is not None:
            for lo, hi in ranges:
                range_guard(lo, hi + pd.Timedelta(nanoseconds=1))
