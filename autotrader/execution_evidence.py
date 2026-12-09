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

VERSION = 2
EXECUTION_POLICY = "strictly_later_open_last_complete_bar_open_exit_v1"
CRYPTO_FUNDING_RATE = 0.0001
PERFORMANCE_FIELDS = (
    "total_return", "max_drawdown", "sharpe", "train_sharpe", "trade_count", "win_rate",
    "train_pass_rate", "train_mean_window_ret", "oos_pass_rate", "oos_mean_window_ret",
    "stretch_25_pass_rate", "sessions", "trades_per_session", "windows", "fitness",
)


def unavailable_result(result: dict) -> dict:
    return dict(result, **dict.fromkeys(PERFORMANCE_FIELDS))


def _number(value, *, positive=False, nonnegative=False):
    if (isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating))
            or not math.isfinite(value) or (positive and value <= 0) or (nonnegative and value < 0)):
        raise ValueError("Invalid economic execution value")
    return value



def persist(root: Path, evidence: dict) -> dict:
    raw = canonical(evidence).encode()
    sha = hashlib.sha256(raw).hexdigest()
    ref = {"version": evidence["version"], "sha256": sha, "status": evidence["status"]}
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
    if (not isinstance(ref, dict) or ref.get("version") not in {1, VERSION}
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
    if evidence.get("version") != ref["version"] or evidence.get("status") != ref.get("status"):
        raise ValueError("Execution evidence schema or status mismatch")
    return evidence


def grid_rows(cohort) -> list[list[str]]:
    return [
        [label.isoformat(), open_at.isoformat(), available.isoformat()]
        for label, open_at, available in zip(cohort.labels, cohort.opens, cohort.available, strict=True)
    ]


def reprice(initial: float, marks: list[dict], events: list[dict], *, funding_rate=None, mark_times=None) -> list[dict]:
    """Replay cash and positions and verify every retained mark."""
    _number(initial, positive=True)
    if funding_rate is not None:
        _number(funding_rate, positive=True)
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
    funding_slots = set()
    observed_slots = set()
    for bar, mark in enumerate(marks):
        _number(mark["cash"])
        _number(mark["equity"])
        for price in mark["marks"].values():
            _number(price, positive=True)
        last_phase = -1
        funded = set()
        for event in by_bar[bar]:
            code, kind = event["symbol"], event["kind"]
            phase = {"exit": 0, "entry": 1, "financing": 2}.get(kind)
            if phase is None or phase < last_phase:
                raise ValueError("Execution events are out of phase")
            last_phase = phase
            if kind == "financing":
                if funding_rate is None or code not in positions or code not in mark["marks"]:
                    raise ValueError("Financing is not permitted")
                from backtest.engines._market_hooks import FUNDING_HOURS

                ts = pd.Timestamp(event["timestamp"])
                if ts.tz is None or ts.utcoffset() != pd.Timedelta(0):
                    raise ValueError("Financing settlement requires UTC")
                key = (code, ts.date(), ts.hour if ts.hour in FUNDING_HOURS else None)
                if key in funding_slots:
                    raise ValueError("Duplicate financing settlement")
                funding_slots.add(key)
                funded.add(code)
                pos = positions[code]
                _equal(_number(event["cost"]), pos["size"] * mark["marks"][code] * funding_rate * pos["direction"])
                financing += event["cost"]
                cash -= event["cost"]
                continue
            for key in ("price", "size", "margin"):
                _number(event[key], positive=True)
            _number(event["fee"], nonnegative=True)
            if type(event["direction"]) is not int or event["direction"] not in {-1, 1}:
                raise ValueError("Invalid execution direction")
            if kind == "entry":
                if code in positions or event["direction"] not in {-1, 1}:
                    raise ValueError("Invalid evidence position entry")
                _equal(event["margin"], event["size"] * event["price"])
                if event["margin"] + event["fee"] > cash + 1e-7:
                    raise ValueError("Execution entry exceeds available capital")
                positions[code] = event
                fees += event["fee"]
                cash -= event["margin"] + event["fee"]
            elif kind == "exit":
                if code not in positions:
                    raise ValueError("Execution exit has no open position")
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
        if funding_rate is not None and mark_times is not None:
            from backtest.engines._market_hooks import FUNDING_HOURS

            ts = pd.Timestamp(mark_times[bar])
            slot = (ts.date(), ts.hour if ts.hour in FUNDING_HOURS else None)
            expected = set() if slot in observed_slots else set(positions)
            if funded != expected:
                raise ValueError("Missing or unexpected approved financing event")
            observed_slots.add(slot)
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
    if not math.isclose(_number(actual), _number(expected), rel_tol=1e-10, abs_tol=1e-8):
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
    accounting = reprice(engine.initial_capital, marks, events, funding_rate=getattr(engine, "funding_rate", None))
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


def _approved_model(evidence: dict, *, partition="train"):
    from autotrader.config import PipelineConfig
    from autotrader.simulator import SLEEVES
    from autotrader.strategy_space import TIMEFRAMES, bars_per_year_for

    evaluation = evidence["evaluation"]
    sleeve, interval = evaluation["sleeve"], evaluation["interval"]
    cohort = evidence["cohort"]
    if (sleeve not in SLEEVES or interval not in TIMEFRAMES or evaluation["partition"] != partition
            or cohort["interval"] != interval or cohort.get("execution_policy") != EXECUTION_POLICY
            or cohort.get("terminal_policy") != "mark_only"):
        raise ValueError("Unsupported approved execution policy")
    cfg = PipelineConfig.from_overrides(evidence["config"])
    crypto = sleeve == "crypto"
    if (cohort["calendar"] == "24/7") != crypto:
        raise ValueError("Approved execution market mismatch")
    capital = cfg.capital.crypto_usd if crypto else cfg.capital.equities_usd
    friction = cfg.friction
    _equal(evidence["initial_equity"], capital)
    _equal(evidence["bars_per_year"], bars_per_year_for(interval, sleeve))
    assumptions = {
        "mark_only_terminal": True, "fees_already_in_equity": True,
        "slippage_rate": friction.crypto_slippage if crypto else friction.equity_slippage,
        "funding_rate": CRYPTO_FUNDING_RATE if crypto else None,
    }
    if (digest(evidence["execution"]) != digest(assumptions)
            or evidence["engine"] != ("CryptoEngine" if crypto else "GlobalEquityEngine")):
        raise ValueError("Execution evidence does not match approved cost model")
    fee = friction.crypto_taker_fee + friction.crypto_fee_bump if crypto else 0.0
    return cfg, fee, assumptions


def reconstruct(evidence: dict, *, partition="train") -> dict:
    """Rebuild the managed result's performance and ranking metrics."""
    from autotrader.simulator import SimulationResult, _score_equity, marked_drawdown

    if evidence["status"] != "completed":
        raise ValueError("No completed return series")
    cfg, fee, assumptions = _approved_model(evidence, partition=partition)
    cohort = evidence["cohort"]
    grid = evidence["grid"]
    lead = cohort["lead_bars"]
    rows = evidence["observations"]
    if digest(grid) != cohort["grid_sha256"] or len(rows) != cohort["scored_bars"] or len(rows) != len(grid) - lead:
        raise ValueError("Incomplete or altered execution evidence grid")
    initial = evidence["initial_equity"]
    scored_grid = grid[lead:]
    universe = set(cohort["symbols"])
    scheduled = set(cohort["scheduled_exit_opens"])
    for row, (_, opened, _) in zip(rows, scored_grid, strict=True):
        if opened in scheduled and row["marks"]:
            raise ValueError("Positions remain open at scheduled session exit")
    for event in evidence["events"]:
        slot = event["bar"]
        if type(slot) is not int or not 0 <= slot < len(scored_grid) or event["symbol"] not in universe:
            raise ValueError("Execution event outside scored grid or universe")
        at_mark = event["kind"] == "financing" or event.get("reason") == "liquidation"
        if event["timestamp"] != scored_grid[slot][2 if at_mark else 1]:
            raise ValueError("Execution event timestamp disagrees with availability")
        if event["kind"] != "financing":
            if (event["kind"] == "exit" and event.get("reason") not in {"signal", "scheduled_session_exit"}):
                raise ValueError("Exit reason is outside approved execution")
            scheduled_bar = event["timestamp"] in scheduled
            if (scheduled_bar and event["kind"] != "exit"
                    or (event.get("reason") == "scheduled_session_exit") != scheduled_bar):
                raise ValueError("Invalid scheduled exit event")
            _number(event["reference_price"], positive=True)
            _equal(event["size"], round(event["size"], 6 if fee or assumptions["funding_rate"] else 2))
            _equal(event["fee"], event["price"] * event["size"] * fee)
            side = event["direction"] if event["kind"] == "entry" else -event["direction"]
            _equal(event["price"], event["reference_price"] * (1 + side * evidence["execution"]["slippage_rate"]))
            _equal(event["slippage_cost"], side * event["size"] * (event["price"] - event["reference_price"]))
    accounting = reprice(initial, rows, evidence["events"], funding_rate=assumptions["funding_rate"],
                         mark_times=[row[2] for row in scored_grid])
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
    _score_equity(result, equity, cfg, 0, initial, evidence["bars_per_year"])
    fields = (
        "ok", "total_return", "max_drawdown", "trade_count", "win_rate", "windows", "fitness",
        "train_sharpe", "sharpe", "train_pass_rate", "train_mean_window_ret",
        "oos_pass_rate", "oos_mean_window_ret", "stretch_25_pass_rate", "sessions", "trades_per_session",
        "gate_passed",
    )
    data = result.to_dict()
    return {key: data[key] for key in fields}


def verify_result(root: Path, metadata: dict, result: dict) -> None:
    """Verify durable bytes, experiment identity, reconciliation and ranked metrics."""
    evidence = read(root, result.get("execution_evidence"))
    version = metadata.get("return_evidence_version", VERSION)
    if evidence.get("version") != version or version not in {1, VERSION}:
        raise ValueError("Execution evidence version is not approved")
    for key, value in (
        ("cohort", metadata["scored_cohort"]), ("config", metadata["config"]), ("dataset", metadata["dataset"]),
        ("evaluation", {key: result[key] for key in ("gid", "genome", "sleeve", "interval", "partition")}),
    ):
        if digest(evidence.get(key)) != digest(value):
            raise ValueError(f"Execution evidence does not match {key}")
    if evidence["status"] == "failed" and not result["ok"]:
        if ("observations" in evidence or "events" in evidence or evidence.get("error") != result.get("error")
                or result.get("gate_passed") or (version == VERSION and
                    any(key not in result or result[key] is not None for key in PERFORMANCE_FIELDS))):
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
    parser.add_argument("--version", type=int, default=VERSION)
    args = parser.parse_args()
    evidence = read(args.directory, {"version": args.version, "status": "completed", "sha256": args.sha256})
    print(json.dumps(reconstruct(evidence), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
