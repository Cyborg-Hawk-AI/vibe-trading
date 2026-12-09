"""Durable, content-addressed evidence for managed scored evaluations."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import tempfile
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

from autotrader.journal import canonical, digest

VERSION = 1


def persist(root: Path, evidence: dict) -> dict:
    raw = canonical(evidence).encode()
    sha = hashlib.sha256(raw).hexdigest()
    ref = {"version": VERSION, "sha256": sha, "status": evidence["status"]}
    root.mkdir(parents=True, exist_ok=True)
    # The registry may be the first writer to create the sidecar directory.
    _sync_dir(root.parent)
    path = root / f"{sha}.json.gz"
    with tempfile.NamedTemporaryFile(dir=root, prefix=".pending-", delete=False) as staged:
        pending = Path(staged.name)
        try:
            with gzip.GzipFile(fileobj=staged, mode="wb", filename="", mtime=0) as compressed:
                compressed.write(raw)
            staged.flush()
            os.fsync(staged.fileno())
            try:
                os.link(pending, path)
            except FileExistsError:
                read(root, ref)
            _sync_dir(root)
        finally:
            pending.unlink()
    return ref


def _sync_dir(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read(root: Path, ref: dict) -> dict:
    if (not isinstance(ref, dict) or ref.get("version") != VERSION
            or not re.fullmatch(r"[0-9a-f]{64}", str(ref.get("sha256", "")))):
        raise ValueError("Invalid execution evidence reference")
    try:
        raw = gzip.decompress((root / f"{ref['sha256']}.json.gz").read_bytes())
    except (OSError, EOFError, zlib.error) as exc:
        raise ValueError("Missing or corrupt execution evidence") from exc
    sha = hashlib.sha256(raw).hexdigest()
    if sha != ref["sha256"]:
        raise ValueError("Execution evidence digest mismatch")
    evidence = json.loads(raw)
    if evidence.get("version") != VERSION or evidence.get("status") != ref.get("status"):
        raise ValueError("Execution evidence schema or status mismatch")
    return evidence


def grid_rows(cohort) -> list[list[str]]:
    return [
        [label.isoformat(), open_at.isoformat(), available.isoformat()]
        for label, open_at, available in zip(cohort.labels, cohort.opens, cohort.available, strict=True)
    ]


def reprice(initial: float, marks: list[dict], events: list[dict]) -> list[dict]:
    """Replay cash and positions and verify every retained mark."""
    cash, realized, fees, financing, previous = initial, 0., 0., 0., initial
    positions = {}
    by_bar = [[] for _ in marks]
    previous_bar = -1
    for event in events:
        slot = event["bar"]
        if type(slot) is not int or not 0 <= slot < len(marks) or slot < previous_bar:
            raise ValueError("Execution event outside scored observations")
        by_bar[slot].append(event)
        previous_bar = slot
    rows = []
    for bar, mark in enumerate(marks):
        for event in by_bar[bar]:
            code, kind = event["symbol"], event["kind"]
            if kind == "financing":
                if code not in positions:
                    raise ValueError("Financing event without an open position")
                financing += event["cost"]
                cash -= event["cost"]
            elif kind == "entry":
                if code in positions or event["direction"] not in {-1, 1}:
                    raise ValueError("Invalid evidence position entry")
                _equal(event["margin"], event["size"] * event["price"])
                positions[code] = event
                fees += event["fee"]
                cash -= event["margin"] + event["fee"]
            elif kind == "exit":
                entry = positions.pop(code)
                for key in ("size", "direction", "margin"):
                    _equal(entry[key], event[key])
                pnl = entry["direction"] * entry["size"] * (event["price"] - entry["price"])
                _equal(event["gross_pnl"], pnl)
                realized += pnl
                fees += event["fee"]
                cash += entry["margin"] + pnl - event["fee"]
            else:
                raise ValueError("Unknown execution evidence event")
        if set(mark["marks"]) != set(positions):
            raise ValueError("Open positions and close marks disagree")
        margin = sum(position["margin"] for position in positions.values())
        unrealized = sum(
            position["direction"] * position["size"] * (mark["marks"][code] - position["price"])
            for code, position in positions.items()
        )
        equity = mark["equity"]
        _equal(cash, mark["cash"])
        _equal(equity, cash + margin + unrealized)
        _equal(equity, initial + realized - fees - financing + unrealized)
        row = dict(
            gross_realized_pnl=realized, unrealized_pnl=unrealized, margin=margin,
            fees=fees, financing=financing, net_realized_pnl=realized - fees - financing,
            period_return=(equity / previous - 1) if previous > 0 else None,
            initial_capital_normalized_pnl=(equity - previous) / initial,
        )
        rows.append(row)
        previous = equity
    return rows


def _equal(actual: float, expected: float) -> None:
    if not math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-8):
        raise ValueError("Execution evidence does not reconcile")


def completed(engine, cohort, frames, config: dict, dataset: dict, result, bars_per_year: float) -> dict:
    if engine.research_positions is None or engine.research_events is None:
        raise ValueError("Missing managed execution ledger")
    rows = grid_rows(cohort)
    marks = [
        {"cash": snapshot.capital, "equity": snapshot.equity, "marks": prices}
        for snapshot, prices in zip(engine.equity_snapshots, engine.research_positions, strict=True)
    ]
    if len(marks) != len(rows) - cohort.lead:
        raise ValueError("Incomplete managed return grid")
    events = []
    for event in engine.research_events:
        event = dict(event)
        if event["kind"] != "financing":
            location = event["bar"] + cohort.lead
            at_mark = event.get("reason") == "liquidation"
            reference = float(frames[event["symbol"]]["close" if at_mark else "open"].iat[location])
            direction = event["direction"] if event["kind"] == "entry" else -event["direction"]
            event.update(reference_price=reference, slippage_cost=direction * (event["price"] - reference)
                         * event["size"])
        events.append(event)
    accounting = reprice(engine.initial_capital, marks, events)
    return {
        "version": VERSION, "status": "completed",
        "cohort": cohort.specification, "grid": rows, "initial_equity": engine.initial_capital,
        "config": config, "dataset": dataset,
        "evaluation": {key: getattr(result, key) for key in ("gid", "genome", "sleeve", "interval", "partition")},
        "engine": engine.__class__.__name__, "bars_per_year": bars_per_year,
        "execution": {
            "mark_only_terminal": True, "slippage_rate": (
                engine.slippage_rate if cohort.calendar == "24/7" else engine.slippage_us
            ),
            "funding_rate": getattr(engine, "funding_rate", None),
            "fees_already_in_equity": True,
        },
        "observations": [dict(mark, **row) for mark, row in zip(marks, accounting, strict=True)],
        "events": events,
    }


def reconstruct(evidence: dict) -> dict:
    """Rebuild the managed result's performance and ranking metrics."""
    from autotrader.config import PipelineConfig
    from autotrader.simulator import SimulationResult, _score_equity, marked_drawdown

    if evidence["status"] != "completed":
        raise ValueError("No completed return series")
    cohort = evidence["cohort"]
    grid = evidence["grid"]
    lead = cohort["lead_bars"]
    rows = evidence["observations"]
    if digest(grid) != cohort["grid_sha256"] or len(rows) != cohort["scored_bars"] or len(rows) != len(grid) - lead:
        raise ValueError("Incomplete or altered execution evidence grid")
    initial = evidence["initial_equity"]
    scored_grid = grid[lead:]
    universe = set(cohort["symbols"])
    for event in evidence["events"]:
        slot = event["bar"]
        if type(slot) is not int or not 0 <= slot < len(scored_grid) or event["symbol"] not in universe:
            raise ValueError("Execution event outside scored grid or universe")
        at_mark = event["kind"] == "financing" or event.get("reason") == "liquidation"
        if event["timestamp"] != scored_grid[slot][2 if at_mark else 1]:
            raise ValueError("Execution event timestamp disagrees with availability")
        if event["kind"] != "financing":
            side = event["direction"] if event["kind"] == "entry" else -event["direction"]
            _equal(event["price"], event["reference_price"] * (1 + side * evidence["execution"]["slippage_rate"]))
            _equal(event["slippage_cost"], side * event["size"] * (event["price"] - event["reference_price"]))
    accounting = reprice(initial, rows, evidence["events"])
    if any(any(mark[k] != v for k, v in derived.items())
           for mark, derived in zip(rows, accounting, strict=True)):
        raise ValueError("Stored return or accounting series does not reconcile")
    labels = [row[0] for row in grid[lead:]]
    index = pd.DatetimeIndex(pd.to_datetime(labels, utc=True))
    if evidence["evaluation"]["interval"] == "1D":
        index = index.tz_localize(None)
    else:
        index = index.tz_convert(cohort["session_timezone"])
    equity = pd.Series([row["equity"] for row in rows], index=index)
    closed = [event["gross_pnl"] for event in evidence["events"] if event["kind"] == "exit"]
    result = SimulationResult(**evidence["evaluation"], ok=False, trade_count=len(closed))
    result.total_return = float(equity.iloc[-1] / initial - 1)
    result.max_drawdown = marked_drawdown(equity, initial)
    result.win_rate = float(np.mean(np.asarray(closed) > 0)) if closed else 0.
    cfg = PipelineConfig.from_overrides(evidence["config"])
    _score_equity(result, equity, cfg, 0, initial, evidence["bars_per_year"])
    fields = (
        "ok", "total_return", "max_drawdown", "trade_count", "win_rate", "windows", "fitness",
        "train_sharpe", "sharpe", "train_pass_rate", "train_mean_window_ret",
    )
    data = result.to_dict()
    return {key: data[key] for key in fields}


def verify_result(root: Path, metadata: dict, result: dict) -> None:
    """Verify durable bytes, experiment identity, reconciliation and ranked metrics."""
    evidence = read(root, result.get("execution_evidence"))
    for key, value in (
        ("cohort", metadata["scored_cohort"]), ("config", metadata["config"]), ("dataset", metadata["dataset"]),
        ("evaluation", {key: result[key] for key in ("gid", "genome", "sleeve", "interval", "partition")}),
    ):
        if digest(evidence.get(key)) != digest(value):
            raise ValueError(f"Execution evidence does not match {key}")
    if evidence["status"] == "failed" and not result["ok"]:
        if "observations" in evidence or evidence.get("error") != result.get("error"):
            raise ValueError("Invalid failed execution evidence")
        return
    if evidence["status"] != "completed":
        raise ValueError("Successful result requires completed execution evidence")
    metrics = reconstruct(evidence)
    if any(digest(result[key]) != digest(value) for key, value in metrics.items()):
        raise ValueError("Execution evidence metrics disagree with result")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("sha256")
    args = parser.parse_args()
    evidence = read(args.directory, {"version": VERSION, "status": "completed", "sha256": args.sha256})
    print(json.dumps(reconstruct(evidence), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
