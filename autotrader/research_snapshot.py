"""Class C frozen research snapshots (Phase 2A.0.6).

A snapshot is a content-addressed, read-only copy of verified files from the shared historical tree
(classes A/E), selected by category and partition, with a manifest. Experiments register the snapshot
SHA-256 and read only through ``load_snapshot``; refreshing the historical tree never changes a snapshot.

    python -m autotrader.research_snapshot freeze --root <historical root> --out <snapshots dir> \
        --category crypto/spot_bars/daily --partitions year=2021 year=2022 --purpose "<experiment>"
    python -m autotrader.research_snapshot verify <snapshot dir>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from autotrader.research_dev.phase1c4.integration import DEVELOPMENT_BOUNDARY
from marketdata_live.reader import load_historical

SCHEMA_VERSION = 1
ALLOWED_ELIGIBILITY = {"development_diagnostic_only", "development"}
TIME_COLUMNS = ("ts", "observation_date", "filed", "block_timestamp")


class SnapshotError(ValueError):
    pass


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical(doc: dict) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), default=str).encode()


def _period(frame: pd.DataFrame) -> tuple[str | None, str | None]:
    for col in TIME_COLUMNS:
        if col in frame.columns and len(frame):
            ts = pd.to_datetime(frame[col], utc=True)
            if ts.max() >= DEVELOPMENT_BOUNDARY:
                raise SnapshotError(f"{col} reaches {ts.max()}: outside the pre-2024 development boundary")
            return ts.min().isoformat(), ts.max().isoformat()
    return None, None


def freeze(root: Path, out: Path, categories: dict[str, list[str] | None], *, purpose: str,
           created: datetime | None = None) -> dict:
    """Copy verified files into ``out/<snapshot sha>``; returns the manifest. Never overwrites."""
    root, out = Path(root), Path(out)
    entries, sources, instruments, rows = {}, [], set(), 0
    periods = []
    for category, partitions in sorted(categories.items()):
        src = root / category
        frame, meta = load_historical(src, partitions=partitions)  # verifies every selected file hash
        if meta.get("eligibility") not in ALLOWED_ELIGIBILITY:
            raise SnapshotError(f"{category}: eligibility {meta.get('eligibility')!r} cannot enter a development snapshot")
        periods.append(_period(frame))
        files = json.loads((src / "dataset.json").read_text())["files"]
        chosen = sorted(n for n in files if partitions is None or n.split("/")[0] in partitions)
        if not chosen:
            raise SnapshotError(f"{category}: no files selected")
        for name in chosen:
            digest = files[name]["sha256"] if isinstance(files[name], dict) else files[name]
            entries[f"{category}/{name}"] = {"sha256": digest, "rows": files[name].get("rows") if isinstance(files[name], dict) else None}
        for col in ("instrument_id", "series"):
            if col in frame.columns:
                instruments |= set(frame[col].astype(str).unique())
        rows += len(frame)
        sources.append({"category": category, "partitions": partitions, "dataset_sha256": _sha(src / "dataset.json"),
                        "batch_manifest_sha256": meta.get("batch_manifest_sha256"), "eligibility": meta.get("eligibility"),
                        "sources": meta.get("sources"), "limits": meta.get("limits")})
    starts = [p[0] for p in periods if p[0]]
    ends = [p[1] for p in periods if p[1]]
    body = {"schema_version": SCHEMA_VERSION, "classification": "C", "purpose": purpose,
            "files": entries, "sources": sources, "instruments": sorted(instruments), "observations": rows,
            "period": {"start": min(starts) if starts else None, "end": max(ends) if ends else None},
            "eligibility": sorted({s["eligibility"] for s in sources}),
            "restrictions": ["development data only; never holdout or qualification evidence",
                             "experiments must register snapshot_sha256 before reading outcomes",
                             "licence terms of every source apply; no redistribution"],
            "transformation_version": "acquisition_processing schema 1"}
    snapshot_sha = hashlib.sha256(_canonical(body)).hexdigest()
    target = out / snapshot_sha
    if target.exists():
        verify(target)
        return json.loads((target / "snapshot.json").read_text())
    staging = out / f".{snapshot_sha}.staging"
    if staging.exists():
        shutil.rmtree(staging)
    for rel in entries:
        dst = staging / "files" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / rel, dst)
        if _sha(dst) != entries[rel]["sha256"]:
            raise SnapshotError(f"{rel} changed while copying")
    manifest = {**body, "snapshot_sha256": snapshot_sha,
                "created": (created or datetime.now(UTC)).isoformat()}
    (staging / "snapshot.json").write_text(json.dumps(manifest, indent=1, sort_keys=True, default=str) + "\n")
    for path in staging.rglob("*"):
        os.chmod(path, 0o444 if path.is_file() else 0o555)
    os.rename(staging, target)
    return manifest


def verify(snapshot_dir: Path) -> dict:
    """Refuse any added, missing or modified file, and any edited manifest."""
    snapshot_dir = Path(snapshot_dir)
    manifest = json.loads((snapshot_dir / "snapshot.json").read_text())
    body = {k: v for k, v in manifest.items() if k not in ("snapshot_sha256", "created")}
    if hashlib.sha256(_canonical(body)).hexdigest() != manifest["snapshot_sha256"] or snapshot_dir.name != manifest["snapshot_sha256"]:
        raise SnapshotError("snapshot manifest does not match its identity")
    present = {p.relative_to(snapshot_dir / "files").as_posix() for p in (snapshot_dir / "files").rglob("*") if p.is_file()}
    if present != set(manifest["files"]):
        raise SnapshotError(f"snapshot file set differs: extra {sorted(present - set(manifest['files']))[:3]}, "
                            f"missing {sorted(set(manifest['files']) - present)[:3]}")
    for rel, entry in manifest["files"].items():
        if _sha(snapshot_dir / "files" / rel) != entry["sha256"]:
            raise SnapshotError(f"{rel} differs from the snapshot manifest")
    return manifest


def load_snapshot(snapshot_dir: Path, registered_sha256: str, category: str, partitions: list[str] | None = None) -> pd.DataFrame:
    """Read a registered snapshot only; refuses an unregistered identity or a modified snapshot."""
    manifest = verify(snapshot_dir)
    if manifest["snapshot_sha256"] != registered_sha256:
        raise SnapshotError("snapshot is not the one registered for this experiment")
    names = sorted(r for r in manifest["files"] if r.startswith(category + "/")
                   and (partitions is None or r[len(category) + 1:].split("/")[0] in partitions))
    if not names:
        raise SnapshotError(f"{category} is not in the registered snapshot")
    return pd.concat([pd.read_parquet(Path(snapshot_dir) / "files" / n) for n in names], ignore_index=True)


def registry(out: Path) -> list[dict]:
    """Frozen-snapshot registry: every verified snapshot under ``out``."""
    docs = []
    for d in sorted(Path(out).iterdir()) if Path(out).exists() else []:
        if d.is_dir() and len(d.name) == 64 and (d / "snapshot.json").exists():
            m = verify(d)
            docs.append({k: m[k] for k in ("snapshot_sha256", "created", "purpose", "observations", "period", "eligibility")}
                        | {"files": len(m["files"]), "instruments": len(m["instruments"])})
    return docs


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("--root", type=Path, required=True)
    f.add_argument("--out", type=Path, required=True)
    f.add_argument("--category", required=True, action="append")
    f.add_argument("--partitions", nargs="*")
    f.add_argument("--purpose", required=True)
    v = sub.add_parser("verify")
    v.add_argument("snapshot", type=Path)
    a = p.parse_args(argv)
    if a.cmd == "freeze":
        m = freeze(a.root, a.out, {c: a.partitions for c in a.category}, purpose=a.purpose)
    else:
        m = verify(a.snapshot)
    print(json.dumps({k: m[k] for k in ("snapshot_sha256", "observations", "period")}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
