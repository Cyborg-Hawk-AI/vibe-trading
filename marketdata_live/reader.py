"""Verified read access for downstream research (Phase 2B-2I).

Every read checks the producing manifest's SHA-256 entries first, so consumers
only ever see registered, unmodified bytes. No network access.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd


def _verify(directory: Path, manifest_name: str, files_key: str) -> dict:
    manifest = json.loads((directory / manifest_name).read_text())
    for name, entry in manifest[files_key].items():
        digest = entry["sha256"] if isinstance(entry, dict) else entry
        if name == manifest_name:
            continue
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{directory / name} differs from its manifest")
    return manifest


def load_historical(dataset_dir: Path, series: list[str] | None = None) -> tuple[pd.DataFrame, dict]:
    """Class A/E historical dataset written by autotrader.acquisition_processing."""
    dataset_dir = Path(dataset_dir)
    report = _verify(dataset_dir, "dataset.json", "files")
    frame = pd.concat([pd.read_parquet(dataset_dir / name) for name in sorted(report["files"])], ignore_index=True)
    if series is not None:
        frame = frame[frame["series"].isin(series)]
    return frame.reset_index(drop=True), {k: report[k] for k in ("dataset_id", "eligibility", "batch_manifest_sha256")}


def load_live(session_dir: Path, channel: str) -> tuple[pd.DataFrame, dict]:
    """Class B live session written by marketdata_live.recorder; never a holdout or frozen input."""
    session_dir = Path(session_dir)
    manifest = _verify(session_dir, "manifest.json", "files")
    frame = pd.read_parquet(session_dir / f"{channel}.parquet")
    if set(frame["venue"]) != {manifest["venue"]} or set(frame["classification"]) != {"B_live_observation"}:
        raise ValueError("Session mixes venues or classifications")
    return frame, {k: manifest[k] for k in ("session", "provider", "venue", "feed", "classification",
                                            "eligibility", "license_status", "clock_offset")}
