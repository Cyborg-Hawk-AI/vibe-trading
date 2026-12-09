"""Paper requires a clean scored window and clean indicator lead-in."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path

import pandas as pd

from autotrader.data import require_unprotected_range


def require_paper_range(start, end) -> None:
    require_unprotected_range(start, end)
    record = os.environ.get("AUTOTRADER_PAPER_BLACKOUT_RECORD")
    key = os.environ.get("AUTOTRADER_PAPER_BLACKOUT_PUBLIC_KEY")
    if record is None and key is None:
        return
    if not record or not key:
        raise PermissionError("Incomplete externally provisioned paper blackout policy")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from autotrader.validation_custody import signed_record

    try:
        payload = signed_record(Ed25519PublicKey.from_public_bytes(Path(key).read_bytes()),
                                json.loads(Path(record).read_bytes()), "paper_blackouts", datetime.now(UTC))
        first, last = pd.Timestamp(start), pd.Timestamp(end)
        for lower, upper in payload["ranges"]:
            lo, hi = pd.Timestamp(lower, tz=first.tz), pd.Timestamp(upper, tz=first.tz)
            if pd.isna(lo) or pd.isna(hi) or not lo < hi:
                raise ValueError("Invalid paper blackout bounds")
            if first < hi and lo < last:
                raise ValueError("Paper window or indicator lead-in overlaps an external blackout")
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise PermissionError("Paper access denied by external blackout policy") from exc


def require_paper_observations(frames) -> None:
    for frame in frames.values():
        if frame.empty:
            continue
        index = pd.DatetimeIndex(frame.index)
        if index.hasnans:
            raise PermissionError("Paper requires observable timestamps")
        require_paper_range(index.min(), index.max() + pd.Timedelta(nanoseconds=1))
        if index.tz is not None:
            utc = index.tz_convert("UTC")
            require_paper_range(utc.min(), utc.max() + pd.Timedelta(nanoseconds=1))
