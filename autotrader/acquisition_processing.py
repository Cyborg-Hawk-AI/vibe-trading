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

from autotrader.acquisition_batch import ADAPTERS, SEC_KEY, _read_regular, check_identity, verify_batch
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
    frames = []
    for permit, obj, entry, rows in _verified_objects(published, manifest, authority):
        frame = pd.DataFrame(rows, columns=["series", "observation_date", "period", "value"])
        frame["object_id"], frame["raw_sha256"] = obj.object_id, entry["raw_sha256"]
        frames.append(frame)
    data = pd.concat(frames, ignore_index=True)
    data.insert(0, "provider", permit.provider)
    data.insert(1, "batch_id", permit.batch_id)
    data["observation_date"] = pd.to_datetime(data["observation_date"])
    return data


def _verified_objects(published: Path, manifest: dict, authority: Ed25519PublicKey):
    permit = verify_batch(manifest["authorization"], authority)
    objects = {o.object_id: o for o in permit.objects}
    for entry in manifest["objects"]:
        obj = objects[entry["object_id"]]
        payload = _read_regular(published / "raw" / entry["raw_sha256"])
        if sha(payload) != entry["raw_sha256"]:
            raise ValueError("Raw payload integrity failure")
        adapter = ADAPTERS[obj.adapter]
        if adapter.staged:  # published bytes are the worker's pre-cutoff extract
            rows = adapter.staged(payload, obj)
            _assert_staged_window(rows, obj)
        else:
            check_identity(obj, payload)
            rows = adapter.parse(payload, obj)
        if len(rows) != entry["rows"]:
            raise ValueError("Row count differs from the promoted manifest")
        yield permit, obj, entry, rows


def _assert_staged_window(rows: pd.DataFrame, obj) -> None:
    """Defence in depth: a staged extract must hold nothing outside its signed window."""
    for column in ("observation_date", "timestamp", "round_updated_at_utc", "ts"):
        if column in rows and len(rows):
            stamps = pd.to_datetime(rows[column], utc=True, format="ISO8601")
            if stamps.min() < obj.window.start or stamps.max() >= obj.window.end:
                raise ValueError(f"Staged extract {obj.object_id} leaves its signed window")
            return
    if len(rows):
        raise ValueError(f"Staged extract {obj.object_id} has no recognised timestamp")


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
        grid = ("MS" if group["period"].str.contains("-M").any() else "QS" if group["period"].str.contains("-Q").any()
                else "YS" if group["period"].str.endswith("-A").any() else "B")
        expected = pd.date_range(dates.min(), dates.max(), freq=grid)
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


def _write(frame: pd.DataFrame, path: Path) -> dict:
    import pyarrow as pa
    import pyarrow.parquet as pq

    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pandas(frame.reset_index(drop=True), preserve_index=False), path,
                   compression="zstd", write_statistics=True)
    return {"sha256": sha(path.read_bytes()), "rows": len(frame), "bytes": path.stat().st_size}


def _seal(out: Path, report: dict) -> dict:
    (out / "dataset.json").write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n")
    for path in out.rglob("*"):
        os.chmod(path, 0o444 if path.is_file() else 0o555)
    return report


TABLE_PROVIDERS = {"us_sec", "alpaca_crypto", "faironchain", "alpaca_stocks", "databento"}
BAR_KEY = ["instrument_id", "timeframe", "adjustment", "ts"]
TABLE_KEYS = {
    "fundamentals/financial_statements/filings": SEC_KEY,
    "crypto/spot_bars/daily": ["instrument_id", "timeframe", "ts"],
    "crypto/spot_bars/hourly": ["instrument_id", "timeframe", "ts"],
    "crypto/oracle_prices/rounds": ["feed_proxy_address", "global_round_id"],
    "crypto/dex_swaps/events": ["pool_address", "transaction_hash", "log_index"],
    "market_microstructure/quotes_bbo/1min": ["dataset", "databento_instrument_id", "ts"],
    "reference/instrument_definitions/events": ["dataset", "databento_instrument_id", "ts", "security_update_action"],
    **{f"{kind}/{frequency}": BAR_KEY for kind in ("equities", "etfs", "us_listed_unclassified")
       for frequency in ("daily", "hourly")},
}


def _routes(provider: str, obj, rows: pd.DataFrame):
    """(category, partition, rows) by what the observations are; venue and provider stay in the rows."""
    if provider == "us_sec":
        quarter = f"{obj.window.start.year}q{(obj.window.start.month + 2) // 3}"
        return [("fundamentals/financial_statements/filings", f"filed_quarter={quarter}", rows)]
    if provider == "databento" and "schema" in rows and len(rows) and rows["schema"].iloc[0] in ("bbo-1m", "definition"):
        category = {"bbo-1m": "market_microstructure/quotes_bbo/1min",
                    "definition": "reference/instrument_definitions/events"}[rows["schema"].iloc[0]]
        return [(category, f"year={year}", part) for year, part in rows.groupby(rows["ts"].dt.year)]
    if provider in ("alpaca_stocks", "databento"):
        if "adjustment" not in rows:
            rows = rows.assign(adjustment="raw")  # Databento OHLCV is unadjusted
        frequency = {"1Day": "daily", "1Hour": "hourly"}[rows["timeframe"].iloc[0]] if len(rows) else "daily"
        folder = {"EQUITY": "equities", "ETF": "etfs", "UNCLASSIFIED": "us_listed_unclassified"}
        return [(f"{folder[kind]}/{frequency}", f"year={year}", part)
                for (kind, year), part in rows.groupby([rows["security_type"], rows["ts"].dt.year])]
    if provider == "alpaca_crypto":
        category, stamp = "crypto/spot_bars/" + ("daily" if obj.url.find("timeframe=1Day") > 0 else "hourly"), "ts"
    elif "global_round_id" in rows:
        category, stamp = "crypto/oracle_prices/rounds", "round_updated_at_utc"
    else:
        category, stamp = "crypto/dex_swaps/events", "timestamp"
    return [(category, f"year={year}", part) for year, part in rows.groupby(rows[stamp].dt.year)]


def build_table(published: Path, manifest: dict, authority: Ed25519PublicKey, out: Path) -> dict:
    """Event and bar tables: one part file per signed object and partition, written object by object."""
    out.mkdir(parents=True, exist_ok=False)
    files, instruments, total, categories = {}, set(), 0, {}
    for permit, obj, entry, rows in _verified_objects(published, manifest, authority):
        rows = rows.assign(provider=permit.provider, batch_id=permit.batch_id, object_id=obj.object_id,
                           raw_sha256=entry["raw_sha256"])
        if "instrument_id" in rows:
            instruments.update(rows["instrument_id"].unique().tolist())
        for category, partition, part in _routes(permit.provider, obj, rows):
            relative = f"{category}/{partition}/part-{obj.object_id}.parquet"
            files[relative] = _write(part.sort_values(TABLE_KEYS[category]), out / relative)
            categories[category] = categories.get(category, 0) + len(part)
        total += len(rows)
    report = {"dataset_id": manifest["batch_id"], "batch_manifest_sha256": manifest["sha256"], "kind": "table",
              "eligibility": manifest["eligibility"], "complete_batch": manifest["complete"],
              "excluded_objects": manifest["excluded"], "observations": total, "series": len(instruments),
              "instruments": sorted(instruments), "rows_by_category": categories,
              "keys": {c: TABLE_KEYS[c] for c in categories},
              "raw_bytes": manifest["raw_bytes"], "parquet_bytes": sum(f["bytes"] for f in files.values()),
              "files": files, "limits": TABLE_LIMITS[manifest["authorization"]["permit"]["provider"]]}
    return _seal(out, report)


TABLE_LIMITS = {
    "us_sec": ["primary financial statements as reprocessed by the SEC (December 2024 refresh)",
               "availability is the SEC acceptance time (accepted_utc); amendments are separate submissions",
               "fundamental facts are not returns and carry no statistical qualification"],
    "alpaca_crypto": ["single venue (ALPACA); never combined with other venues",
                      "bars without trades (trades == 0) carry quote mid-prices, not transaction prices",
                      "Alpaca market-data terms for stored historical crypto data are unconfirmed (licence CONDITIONAL)"],
    "alpaca_stocks": ["consolidated SIP bars via Alpaca's free plan; adjustment column says raw or split/dividend-adjusted",
                      "current symbols mapped back in time (asof today): survivorship bias, delisted names are absent",
                      "Alpaca market-data terms for stored historical data are unconfirmed (licence CONDITIONAL)"],
    "databento": ["single-venue or consolidated bars as named by venue; never merged across venues",
                  "unadjusted prices; corporate actions not included",
                  "Databento licence and exchange terms for retained historical data unconfirmed (CONDITIONAL)"],
    "faironchain": ["CC BY-SA 4.0: credit Deep Mining Lab / FairOnChain; adaptations distributed must stay CC BY-SA",
                    "oracle rounds and DEX swaps are distinct price types and are never merged with exchange prices",
                    "extract restricted to the signed window by the confined worker; later rows were never stored"],
}


def build_dataset(published: Path, authority: Ed25519PublicKey, out: Path) -> dict:
    manifest = verify_published(published, authority)
    if verify_batch(manifest["authorization"], authority).provider in TABLE_PROVIDERS:
        return build_table(published, manifest, authority, out)
    data, duplicates = deduplicate(observations(published, manifest, authority))
    out.mkdir(parents=True, exist_ok=False)
    files = {}
    for year, group in data.groupby(data["observation_date"].dt.year):
        files[f"year={year}/part-0.parquet"] = _write(group, out / f"year={year}" / "part-0.parquet")
    report = {"dataset_id": manifest["batch_id"], "batch_manifest_sha256": manifest["sha256"],
              "eligibility": manifest["eligibility"], "complete_batch": manifest["complete"],
              "excluded_objects": manifest["excluded"], "observations": len(data), "exact_duplicates_removed": duplicates,
              "series": int(data["series"].nunique()), "raw_bytes": manifest["raw_bytes"],
              "parquet_bytes": sum(f["bytes"] for f in files.values()), "files": files,
              "quality": quality(data), "sufficiency": sufficiency(data),
              "limits": ["availability and vintage times are not verified; retrospective diagnostics only",
                         "Treasury/BLS series are rates and macro data, not tradable returns",
                         "effective n depends on the stated dependence bandwidths; it is not independent information"]}
    return _seal(out, report)


# ---------------------------------------------------------------- historical tree for Phase 2B-2I
# Organized by what the data is, not by who supplied it. Provider, batch and licence live in metadata.
SERIES_KEY = ["series", "period"]


def category(series: str) -> str:
    if series.startswith("UST_PAR_"):
        return "fixed_income/treasury_yields/daily"
    if series.startswith(("CU", "WPU", "EIU")):
        return "macroeconomics/inflation/monthly"
    if series.startswith(("LN", "CES", "JTS")):
        return "macroeconomics/employment/monthly"
    if series.startswith("PRS"):
        return "macroeconomics/productivity/quarterly"
    if series.startswith("BEA_"):
        group = "gdp" if series.startswith("BEA_T1") else "consumption_income"
        return f"macroeconomics/{group}/" + {"Q": "quarterly", "M": "monthly", "A": "annual"}[series[-1]]
    if series.startswith(("FF3_", "FF5_", "MOM_")):
        group = "market_factors" if series.split("_", 1)[1].startswith(("MKT_RF_", "RF_")) else "style_factors"
        return f"factors/{group}/{series.rsplit('_', 1)[1].lower()}"
    raise ValueError(f"No historical category for series {series}")


def default_root() -> Path:
    from autotrader.data import snapshot_dir

    return Path(os.environ.get("VIBE_HISTORICAL_ROOT") or snapshot_dir("historical"))


def _merge(old: pd.DataFrame | None, new: pd.DataFrame, key: list[str]) -> tuple[pd.DataFrame, int]:
    """Append new observations; exact repeats collapse, conflicting values are refused."""
    if old is None:
        return new, len(new)
    both = pd.concat([old, new], ignore_index=True)
    values = both.drop_duplicates(key + ["value"])
    clash = values[values.duplicated(key, keep=False) & ~values["value"].isna()]
    if len(clash):
        raise ValueError(f"Conflicting observations for {clash[key].head(3).to_dict('records')}")
    merged = both.drop_duplicates(key, keep="first")
    return merged, len(merged) - len(old)


def integrate(dataset_dir: Path, root: Path | None = None) -> dict:
    """Route a verified batch dataset into the shared historical tree, partition by partition.

    Only touched partitions are rewritten; every category manifest records its contributing
    batches, licences and net new rows. Readers verify hashes, so an interrupted run is refused
    and a rerun converges (merging is idempotent).
    """
    from marketdata_live.reader import load_historical

    root = Path(root or default_root())
    dataset_dir = Path(dataset_dir)
    source = json.loads((dataset_dir / "dataset.json").read_text())
    if source.get("kind") == "table":
        groups = {}
        keys = source["keys"]
        for name in sorted(source["files"]):
            folder = next(c for c in keys if name.startswith(c + "/"))
            groups.setdefault(folder, []).append((name[len(folder) + 1:], name))
    else:
        frame, _ = load_historical(dataset_dir)
        frame["category"] = frame["series"].map(category)
        frame["year"] = frame["observation_date"].dt.year
        groups = {c: [(f"year={y}/part-0.parquet", g) for y, g in part.groupby("year")] for c, part in frame.groupby("category")}
        keys = {c: SERIES_KEY for c in groups}
    report = {}
    for name, parts in groups.items():
        key = keys[name]
        target = root / name
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target, 0o755)
        meta_path = target / "dataset.json"
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {
            "dataset_id": name, "key": key, "files": {}, "sources": [], "eligibility": source["eligibility"]}
        if any(s["batch_manifest_sha256"] == source["batch_manifest_sha256"] for s in meta["sources"]):
            report[name] = {"net_new": 0, "status": "already integrated"}
            continue
        incoming, net_new = 0, 0
        for partition, part in parts:
            if isinstance(part, str):
                part = pd.read_parquet(dataset_dir / part)
            part = part.drop(columns=["category", "year"], errors="ignore")
            relative = partition
            path = target / relative
            old = pd.read_parquet(path) if path.exists() else None
            merged, added = _merge(old, part, key)
            incoming += len(part)
            net_new += added
            if added:
                staged = target / f".{relative.replace('/', '_')}.staged"
                entry = _write(merged.sort_values(key), staged)
                if path.exists():
                    os.chmod(path.parent, 0o755)
                path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staged, path)
                os.chmod(path, 0o444)
                meta["files"][relative] = entry
        meta["sources"].append({"dataset_id": source["dataset_id"], "batch_manifest_sha256": source["batch_manifest_sha256"],
                                "dataset_sha256": sha((dataset_dir / "dataset.json").read_bytes()),
                                "rows_offered": incoming, "net_new": net_new, "limits": source.get("limits", [])})
        meta["observations"] = sum(f["rows"] for f in meta["files"].values())
        meta["partitions"] = sorted(meta["files"])
        meta["batch_manifest_sha256"] = [s["batch_manifest_sha256"] for s in meta["sources"]]
        staged = target / ".dataset.json.staged"
        staged.write_text(json.dumps(meta, indent=1, sort_keys=True, default=str) + "\n")
        os.replace(staged, meta_path)
        report[name] = {"rows_offered": incoming, "net_new": net_new, "observations": meta["observations"]}
    for name in groups:  # every touched category must verify and read back in full
        frame, _ = load_historical(root / name)
        if len(frame) != json.loads((root / name / "dataset.json").read_text())["observations"]:
            raise ValueError(f"{name} does not read back completely")
    return report


def _returns_information(values: np.ndarray) -> dict:
    from autotrader.stats.returns import long_run_variance

    n = len(values)
    variance = float(np.var(values)) if n else 0.0
    lrv = {str(b): long_run_variance(values, b) for b in BANDWIDTHS if b < n} if n > 1 else {}
    return {"n": n, "sd_pct": math.sqrt(variance) if n else None,
            "effective_n_by_bandwidth": {b: n * variance / v for b, v in lrv.items() if v > 0},
            "mde_mean_pct_alpha05_power80_by_bandwidth": {b: Z_ALPHA05_POWER80 * math.sqrt(v / n) for b, v in lrv.items()}}


def tree_report(root: Path | None = None) -> dict:
    """Cumulative coverage and diagnostic sufficiency of the shared historical tree (metadata only)."""
    root = Path(root or default_root())
    report = {"root_relative": "autotrader/state/data/historical", "categories": {}}
    for meta_path in sorted(set(root.glob("*/*/dataset.json")) | set(root.glob("*/*/*/dataset.json"))):
        name = str(meta_path.parent.relative_to(root))
        meta = json.loads(meta_path.read_text())
        entry = {"dataset_json_sha256": sha(meta_path.read_bytes()), "observations": meta["observations"],
                 "parquet_bytes": sum(f["bytes"] for f in meta["files"].values()), "partitions": len(meta["files"]),
                 "sources": [{k: s[k] for k in ("dataset_id", "batch_manifest_sha256", "rows_offered", "net_new")}
                             for s in meta["sources"]]}
        files = [meta_path.parent / f for f in sorted(meta["files"])]
        if meta["key"] == SERIES_KEY:
            frame = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
            entry["series"] = {s: {"observations": len(g), "first": str(g["observation_date"].min().date()),
                                   "last": str(g["observation_date"].max().date())} for s, g in frame.groupby("series")}
            entry["quality"] = quality(frame)
            entry["sufficiency"] = sufficiency(frame)
            entry["evidence_type"] = "supplementary_indicator" if not name.startswith("factors/") else "factor_returns"
            if name.startswith("factors/"):
                entry["factor_information"] = {s: _returns_information(g.sort_values("observation_date")["value"].to_numpy())
                                               for s, g in frame.groupby("series")}
        elif name.startswith("fundamentals/"):
            frame = pd.concat([pd.read_parquet(f, columns=["adsh", "cik", "form", "filed"]) for f in files])
            subs = frame.drop_duplicates("adsh")
            entry.update(evidence_type="fundamentals", filers=int(subs["cik"].nunique()), submissions=len(subs),
                         first_filed=str(subs["filed"].min()), last_filed=str(subs["filed"].max()),
                         submissions_by_form={k: int(v) for k, v in subs["form"].value_counts().head(12).items()})
        else:
            stamp = {"crypto/oracle_prices/rounds": "round_updated_at_utc", "crypto/dex_swaps/events": "timestamp"}.get(name, "ts")
            import pyarrow.parquet as pq

            wanted = ["instrument_id", stamp] + (["close", "trades", "adjustment"] if stamp == "ts" else [])
            frame = pd.concat([pd.read_parquet(f, columns=[c for c in wanted if c in pq.read_schema(f).names])
                               for f in files], ignore_index=True)
            entry["evidence_type"] = "market_prices" if stamp == "ts" else ("oracle_prices" if "oracle" in name else "dex_swaps")
            per = {}
            keys = ["instrument_id"] + (["adjustment"] if "adjustment" in frame else [])
            for group_key, g in frame.groupby(keys):
                instrument = "|".join(group_key) if isinstance(group_key, tuple) else group_key
                g = g.sort_values(stamp)
                item = {"observations": len(g), "first": str(g[stamp].min()), "last": str(g[stamp].max())}
                if "trades" in g:
                    item["bars_without_trades"] = int((g["trades"] == 0).sum())
                if stamp == "ts":
                    if name.endswith("/daily"):
                        returns = np.diff(np.log(g["close"].to_numpy())) * 100
                        item["daily_log_return_information"] = _returns_information(returns[np.isfinite(returns)])
                per[instrument] = item
            entry["instruments"] = per
        report["categories"][name] = entry
    totals = {}
    for name, entry in report["categories"].items():
        totals[entry.get("evidence_type", "other")] = totals.get(entry.get("evidence_type", "other"), 0) + entry["observations"]
    report["observations_by_evidence_type"] = totals
    report["limits"] = ["counts are stored observations, not independent evidence; overlapping sources are deduplicated by key",
                        "indicators, fundamentals, oracle answers and DEX swaps are not tradable returns of the target universe",
                        "effective n and minimum detectable effects are diagnostic and confer no qualification",
                        "instrument keys are instrument_id|adjustment where adjustments differ; raw and adjusted bars are not independent"]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--published", type=Path)
    parser.add_argument("--authority-key", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--report", type=Path, help="write the cumulative tree report (JSON) and exit")
    parser.add_argument("--integrate", action="store_true", help="also route into the shared historical tree")
    parser.add_argument("--root", type=Path, help="historical tree (default $VIBE_HISTORICAL_ROOT or state/data/historical)")
    args = parser.parse_args(argv)
    if args.report:
        args.report.write_text(json.dumps(tree_report(args.root), indent=1, sort_keys=True, default=str) + "\n")
        return
    if not (args.published and args.authority_key and args.out):
        parser.error("--published, --authority-key and --out are required")
    key = Ed25519PublicKey.from_public_bytes(_read_regular(args.authority_key, 32))
    report = build_dataset(args.published, key, args.out)
    print(json.dumps({k: report[k] for k in ("dataset_id", "observations", "series", "raw_bytes", "parquet_bytes",
                                              "exact_duplicates_removed", "complete_batch") if k in report}, sort_keys=True))
    if args.integrate:
        print(json.dumps(integrate(args.out, args.root), sort_keys=True))


if __name__ == "__main__":
    main()
