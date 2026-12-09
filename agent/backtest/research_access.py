"""Temporary read boundary for Phase 1 research datasets."""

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


def read_unprotected_parquet(path: Path, *, session_timezone: str | None = None) -> pd.DataFrame:
    """Verify timestamp bounds using footer metadata before reading any rows."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    with pq.ParquetFile(path) as parquet:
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
        return parquet.read().to_pandas()
