"""Verified, deterministic processing of a published batch into partitioned Parquet.

Developer side, offline. Re-verifies every published byte, the batch signature
and registration, re-parses raw objects with the signed adapter, resolves exact
duplicates, refuses conflicting observations, writes zstd Parquet partitioned by
year, and reports quality and diagnostic statistical sufficiency. Volume is not
information: effective sample sizes are reported under explicit dependence
bandwidths and never qualify a strategy.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from autotrader.acquisition_batch import ADAPTERS, _read_regular, check_identity, verify_batch
from autotrader.acquisition_policy import encoded, parse_json, sha

Z_ALPHA05_POWER80 = 1.959963984540054 + 0.8416212335729143
BANDWIDTHS = (0, 5, 10, 20)
# series -> (frequency, transform, unit)
SERIES_SPEC = {
    "UST_PAR_10_YR": ("B", "diff_bp", "daily change, basis points"),
    "UST_PAR_2_YR": ("B", "diff_bp", "daily change, basis points"),
    "UST_PAR_3_MO": ("B", "diff_bp", "daily change, basis points"),
    "CUUR0000SA0": ("MS", "log_diff_pct", "monthly CPI-U NSA inflation, percent"),
    "CUSR0000SA0": ("MS", "log_diff_pct", "monthly CPI-U SA inflation, percent"),
    "LNS14000000": ("MS", "diff", "monthly change in unemployment rate, points"),
    "CES0000000001": ("MS", "diff", "monthly change in nonfarm payrolls, thousands"),
}


def verify_published(published: Path, authority: Ed25519PublicKey) -> dict:
    sums = {}
    for line in _read_regular(published / "SHA256SUMS", 1 << 22).decode().splitlines():
        digest, name = line.split("  ", 1)
        sums[name] = digest
    present = {str(p.relative_to(published)) for p in published.rglob("*") if p.is_file() or p.is_symlink()}
    if present - {"SHA256SUMS"} != set(sums):
        raise ValueError("Published directory differs from SHA256SUMS")
    for name, digest in sums.items():
        if sha(_read_regular(published / name)) != digest:
            raise ValueError(f"Digest mismatch for {name}")
    manifest = parse_json(_read_regular(published / "manifest.json"))
    body = dict(manifest)
    if body.pop("sha256") != sha(encoded(body)):
        raise ValueError("Manifest digest mismatch")
    from autotrader.research_registration import verify_registration

    permit = verify_batch(manifest["authorization"], authority)
    verify_registration(manifest["registration"])
    if manifest["registration"]["sha256"] != permit.registration_sha256 or manifest["batch_id"] != permit.batch_id:
        raise ValueError("Manifest registration or batch identity mismatch")
    return manifest


def observations(published: Path, manifest: dict, authority: Ed25519PublicKey) -> pd.DataFrame:
    permit = verify_batch(manifest["authorization"], authority)
    objects = {o.object_id: o for o in permit.objects}
    frames = []
    for entry in manifest["objects"]:
        obj = objects[entry["object_id"]]
        payload = _read_regular(published / "raw" / entry["raw_sha256"])
        if sha(payload) != entry["raw_sha256"]:
            raise ValueError("Raw payload integrity failure")
        check_identity(obj, payload)
        rows = ADAPTERS[obj.adapter].parse(payload, obj)
        if len(rows) != entry["rows"]:
            raise ValueError("Row count differs from the promoted manifest")
        frame = pd.DataFrame(rows, columns=["series", "observation_date", "period", "value"])
        frame["object_id"], frame["raw_sha256"] = obj.object_id, entry["raw_sha256"]
        frames.append(frame)
    data = pd.concat(frames, ignore_index=True)
    data.insert(0, "provider", permit.provider)
    data.insert(1, "batch_id", permit.batch_id)
    data["observation_date"] = pd.to_datetime(data["observation_date"])
    return data


def deduplicate(data: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    key = ["series", "period"]
    conflicts = data.groupby(key)["value"].nunique()
    if (conflicts > 1).any():
        raise ValueError(f"Conflicting duplicate observations: {list(conflicts[conflicts > 1].index[:5])}")
    unique = data.sort_values(key + ["object_id"]).drop_duplicates(key, keep="first")
    return unique.sort_values(["series", "observation_date"]).reset_index(drop=True), len(data) - len(unique)


def quality(data: pd.DataFrame) -> dict:
    report = {}
    for series, all_rows in data.groupby("series"):
        annual = all_rows["period"].str.endswith("M13")
        group = all_rows[~annual]
        dates = pd.DatetimeIndex(group["observation_date"])
        monthly = group["period"].str.contains("-M").any()
        expected = pd.date_range(dates.min(), dates.max(), freq="MS" if monthly else "B")
        report[series] = {"annual_average_rows": int(annual.sum()), "first": str(dates.min().date()), "last": str(dates.max().date()), "observations": len(group),
                          "expected_on_grid": len(expected), "missing_on_grid": int((~expected.isin(dates)).sum()),
                          "off_grid": int((~dates.isin(expected)).sum()), "nonfinite": int((~np.isfinite(group["value"])).sum())}
    return report


def _transform(values: pd.Series, how: str) -> pd.Series:
    if how == "diff_bp":
        return values.diff() * 100
    if how == "log_diff_pct":
        return np.log(values).diff() * 100
    return values.diff()


def sufficiency(data: pd.DataFrame) -> dict:
    from autotrader.data_sufficiency import coverage_diagnostic
    from autotrader.stats.returns import long_run_variance

    out = {}
    for series, (freq, how, unit) in SERIES_SPEC.items():
        group = data[(data["series"] == series) & ~data["period"].str.endswith("M13")]
        if len(group) < 30:
            continue
        levels = group.set_index(pd.DatetimeIndex(group["observation_date"]).tz_localize("UTC"))["value"].sort_index()
        grid = pd.date_range(levels.index.min(), levels.index.max(), freq=freq, tz="UTC")
        on_grid = coverage_diagnostic(grid, levels[levels.index.isin(grid)], warmup=1, bandwidths=(0,))
        x = _transform(levels, how).dropna()
        x = x[np.isfinite(x)]
        n = len(x)
        values = x.to_numpy()
        lrv = {str(b): long_run_variance(values, b) for b in BANDWIDTHS if b < n}
        variance = float(np.var(values))
        decades = x.groupby((x.index.year // 10) * 10).size()
        terciles = pd.qcut(levels.reindex(x.index), 3, labels=["low", "mid", "high"]).value_counts()
        rolling = levels.reindex(x.index).diff(12 if freq == "MS" else 252).dropna()
        out[series] = {
            "unit": unit, "grid_frequency": freq,
            "grid_coverage": {k: on_grid[k] for k in ("expected", "observed", "usable", "complete")},
            "scored_observations": n, "mean": float(values.mean()), "sd": math.sqrt(variance),
            "effective_n_by_bandwidth": {b: n * variance / v for b, v in lrv.items() if v > 0},
            "mde_mean_alpha05_power80_by_bandwidth": {b: Z_ALPHA05_POWER80 * math.sqrt(v / n) for b, v in lrv.items()},
            "regimes": {"by_decade": {str(k): int(v) for k, v in decades.items()},
                        "level_terciles": {str(k): int(v) for k, v in terciles.items()},
                        "rising_vs_falling_year_over_year": {"rising": int((rolling > 0).sum()),
                                                             "falling": int((rolling < 0).sum())}},
            "qualification": "diagnostic_only",
        }
    return out


def build_dataset(published: Path, authority: Ed25519PublicKey, out: Path) -> dict:
    import pyarrow as pa
    import pyarrow.parquet as pq

    manifest = verify_published(published, authority)
    data, duplicates = deduplicate(observations(published, manifest, authority))
    out.mkdir(parents=True, exist_ok=False)
    files = {}
    for year, group in data.groupby(data["observation_date"].dt.year):
        path = out / f"year={year}" / "part-0.parquet"
        path.parent.mkdir()
        table = pa.Table.from_pandas(group.reset_index(drop=True), preserve_index=False)
        pq.write_table(table, path, compression="zstd", write_statistics=True)
        files[str(path.relative_to(out))] = {"sha256": sha(path.read_bytes()), "rows": len(group),
                                             "bytes": path.stat().st_size}
    report = {"dataset_id": manifest["batch_id"], "batch_manifest_sha256": manifest["sha256"],
              "eligibility": manifest["eligibility"], "complete_batch": manifest["complete"],
              "excluded_objects": manifest["excluded"], "observations": len(data), "exact_duplicates_removed": duplicates,
              "series": int(data["series"].nunique()), "raw_bytes": manifest["raw_bytes"],
              "parquet_bytes": sum(f["bytes"] for f in files.values()), "files": files,
              "quality": quality(data), "sufficiency": sufficiency(data),
              "limits": ["availability and vintage times are not verified; retrospective diagnostics only",
                         "Treasury/BLS series are rates and macro data, not tradable returns",
                         "effective n depends on the stated dependence bandwidths; it is not independent information"]}
    (out / "dataset.json").write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n")
    for path in out.rglob("*"):
        os.chmod(path, 0o444 if path.is_file() else 0o555)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--published", type=Path, required=True)
    parser.add_argument("--authority-key", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    key = Ed25519PublicKey.from_public_bytes(_read_regular(args.authority_key, 32))
    report = build_dataset(args.published, key, args.out)
    print(json.dumps({k: report[k] for k in ("dataset_id", "observations", "series", "raw_bytes", "parquet_bytes",
                                              "exact_duplicates_removed", "complete_batch")}, sort_keys=True))


if __name__ == "__main__":
    main()
