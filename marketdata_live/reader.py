"""Verified read access for downstream research (Phase 2B-2I).

Every read checks the producing manifest's SHA-256 entries first, so consumers
only ever see registered, unmodified bytes. No network access.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd


def _verify(directory: Path, manifest_name: str, files_key: str, only: set[str] | None = None) -> dict:
    manifest = json.loads((directory / manifest_name).read_text())
    for name, entry in manifest[files_key].items():
        digest = entry["sha256"] if isinstance(entry, dict) else entry
        if name == manifest_name or (only is not None and name not in only):
            continue
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{directory / name} differs from its manifest")
    return manifest


def load_historical(dataset_dir: Path, series: list[str] | None = None, partitions: list[str] | None = None,
                    filters: list | None = None) -> tuple[pd.DataFrame, dict]:
    """Class A/E historical data: one batch dataset or one category of the shared historical tree.

    partitions: e.g. ["year=2020"] or ["filed_quarter=2023q4"], to read and verify only those files.
    filters: pyarrow row filters, e.g. [("tag", "in", ["Revenues"]), ("form", "==", "10-K")].
    """
    dataset_dir = Path(dataset_dir)
    names = json.loads((dataset_dir / "dataset.json").read_text())["files"]
    chosen = sorted(n for n in names if partitions is None or n.split("/")[0] in partitions)
    report = _verify(dataset_dir, "dataset.json", "files", set(chosen))
    if series is not None:
        filters = (filters or []) + [("series", "in", list(series))]
    frames = [pd.read_parquet(dataset_dir / name, filters=filters or None) for name in chosen]
    frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return frame, {k: report.get(k) for k in ("dataset_id", "eligibility", "batch_manifest_sha256", "sources", "limits")}


def load_live(session_dir: Path, channel: str) -> tuple[pd.DataFrame, dict]:
    """Class B live session written by marketdata_live.recorder; never a holdout or frozen input."""
    session_dir = Path(session_dir)
    manifest = _verify(session_dir, "manifest.json", "files")
    frame = pd.read_parquet(session_dir / f"{channel}.parquet")
    if set(frame["venue"]) != {manifest["venue"]} or set(frame["classification"]) != {"B_live_observation"}:
        raise ValueError("Session mixes venues or classifications")
    return frame, {k: manifest[k] for k in ("session", "provider", "venue", "feed", "classification",
                                            "eligibility", "license_status", "clock_offset")}
