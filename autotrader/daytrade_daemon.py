"""Periodic 5m and 15m training experiments using the shared optimizer.

Run with `python -m autotrader.daytrade_daemon --workers 4`. The daemon
persists its own training state and uses the fixed research partition.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from autotrader.bootstrap import ensure_agent_path, state_dir
from autotrader.checkin import build_cycle_payload, checkin_cycle, objective_text
from autotrader.config import PipelineConfig
from autotrader.daemon import _StopFlag, apply_amendments, merge_amendments, write_track_record
from autotrader.intraday_data import SNAPSHOT_BASE
from autotrader.llm import capture_chat
from autotrader.optimize_loop import evolve_sleeve, prefetch_sleeves
from autotrader.registry import Registry
from autotrader.strategy_space import apply_gene_bounds

ensure_agent_path()

logger = logging.getLogger("autotrader.daytrade")

STATE_NAME = "daytrade_research_state.json"
REGISTRY_NAME = "daytrade_registry.db"
TRACK_RECORD_NAME = "daytrade_research_track_record.md"

# Timeframe gene indices for the intraday horizons (see strategy_space.TIMEFRAMES).
DAYTRADE_TIMEFRAME_BOUNDS = [3, 4]           # 15m / 5m
DAYTRADE_INTERVALS = ("15m", "5m")


def _state_path() -> Path:
    return state_dir() / STATE_NAME


def load_state() -> dict[str, Any]:
    path = _state_path()
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "cycle": 0,
        "amendments": {},
        "gene_bounds": {},
        "cycle_history": [],
        "simulated_trades_total": 0,   # running count across all cycles
    }


def save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def apply_daytrade_profile(
    cfg: PipelineConfig,
    state: dict[str, Any],
    file_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Configure cfg for intraday replay; return worker overrides.

    Precedence: profile throughput defaults < LLM amendments < explicit
    config-file values (``file_overrides`` marks what the file pinned).
    """
    file_overrides = file_overrides or {}
    overrides = apply_amendments(cfg, state)  # amendments + stored gene bounds

    cfg.data.intervals = DAYTRADE_INTERVALS
    overrides.setdefault("data", {})["intervals"] = list(DAYTRADE_INTERVALS)

    # Throughput defaults for the (engine-)expensive intraday evals — an
    # intraday bar costs the same engine work as a daily bar and there are
    # 26-78x more of them. LLM amendments can still retune these.
    amended = state.get("amendments", {})
    defaults = {
        # Supersized after the engine hot-loop rewrite (7.6x faster evals,
        # bit-identical results) — ~7.5x more genomes per cycle at roughly
        # the old cycle wall-clock when run with --workers 7.
        ("evolution", "population_size"): 96,
        ("evolution", "generations"): 20,
        ("data", "equity_universe_size"): 25,
        ("data", "crypto_universe_size"): 12,
        ("data", "penny_universe_size"): 12,
    }
    for (section, key), value in defaults.items():
        if key in amended or key in file_overrides.get(section, {}):
            continue  # amendments / explicit config beat the profile default
        setattr(getattr(cfg, section), key, value)
        overrides.setdefault(section, {})[key] = value

    # Search only the day-trade horizons (after amendments' gene bounds so
    # the LLM can never widen timeframe back out of the intraday band).
    apply_gene_bounds({"timeframe": DAYTRADE_TIMEFRAME_BOUNDS})
    return overrides


def run_daemon(
    *,
    sleeves: list[str],
    config_path: str | None = None,
    workers: int = 0,
    max_cycles: int = 0,
    refresh_data_every: int = 3,
    cooldown_s: float = 30.0,
) -> int:
    state = load_state()
    stopper = _StopFlag()
    stopper.install()
    logger.info(
        "daytrade training daemon starting at cycle %d (sleeves=%s)",
        state["cycle"], sleeves,
    )

    while not stopper.stop:
        cycle = state["cycle"]
        cfg = PipelineConfig.load(config_path)
        cfg_overrides: dict[str, Any] = {}
        if config_path:
            cfg_overrides = json.loads(Path(config_path).read_text(encoding="utf-8"))
        apply_daytrade_profile(cfg, state, file_overrides=cfg_overrides)
        if cycle % max(refresh_data_every, 1) == 0:
            try:
                prefetch_sleeves(sleeves, cfg, snapshot=SNAPSHOT_BASE)
            except Exception:
                logger.exception("Training snapshot refresh failed")

        registry = Registry(state_dir() / REGISTRY_NAME)
        summaries: dict[str, Any] = {}
        cycle_trades = 0
        try:
            for sleeve in sleeves:
                if stopper.stop:
                    break
                try:
                    summaries[sleeve] = evolve_sleeve(
                        sleeve, cfg, registry,
                        snapshot=SNAPSHOT_BASE, workers=workers,
                    )
                except Exception:  # noqa: BLE001 — one bad sleeve must not kill the loop
                    if stopper.stop:
                        break
                    logger.exception("[%s] sleeve failed this cycle; continuing", sleeve)
        finally:
            registry.export_json(state_dir() / "daytrade_registry_export.json")

        if stopper.stop:
            registry.close()
            break

        # Rough simulated-trade counter: sum of trade_count over leaderboard-
        # recorded results is an undercount; use best-effort registry scan.
        try:
            cur = registry._conn.execute(  # noqa: SLF001 — internal daemon use
                "SELECT COALESCE(SUM(json_extract(result_json, '$.trade_count')), 0)"
                " FROM research_trials t JOIN research_experiments e ON e.id = t.experiment_id"
                " WHERE e.partition = 'train'"
            )
            total_registry_trades = int(cur.fetchone()[0])
            cycle_trades = max(total_registry_trades - state.get("_registry_trades_seen", 0), 0)
            state["_registry_trades_seen"] = total_registry_trades
            state["simulated_trades_total"] = (
                int(state.get("simulated_trades_total", 0)) + cycle_trades
            )
        except Exception:  # noqa: BLE001
            pass

        # Cycle-level LLM check-in + amendments.
        all_results = [
            r for s in summaries.values()
            for r in ([s["best_ever"]] if s.get("best_ever") else [])
        ]
        experiment_ids = [s["experiment_id"] for s in summaries.values() if "experiment_id" in s]
        with capture_chat(lambda event: registry.journal.append(
            None, "llm_response", dict(event, experiment_ids=experiment_ids, cycle=cycle),
        )):
            record = checkin_cycle(
                cfg,
                build_cycle_payload(
                    "daytrade:" + "+".join(sleeves), cycle, all_results, {},
                    next(iter(summaries.values()), {}).get("leaderboard", []),
                    objective=objective_text(cfg),
                ),
            )
        accepted = dict(record.get("amendments", {}))
        merge_amendments(state, dict(accepted))

        # Never let an amendment widen timeframe out of the day-trade band.
        state.setdefault("gene_bounds", {})["timeframe"] = DAYTRADE_TIMEFRAME_BOUNDS

        best_train = max((r["train_pass_rate"] for r in all_results), default=None)
        state["cycle_history"] = (state.get("cycle_history", []) + [{
            "cycle": cycle,
            "when": f"{dt.datetime.now():%Y-%m-%d %H:%M}",
            "best_train_pass": best_train,
            "simulated_trades": cycle_trades,
            "amendments_accepted": len(accepted),
        }])[-100:]
        state["cycle"] = cycle + 1
        save_state(state)
        report = write_track_record(cfg, state, TRACK_RECORD_NAME)
        registry.close()
        logger.info("Daytrade training cycle %d done. Report: %s", cycle, report)

        if max_cycles and state["cycle"] >= max_cycles:
            logger.info("reached --max-cycles=%d; stopping", max_cycles)
            break
        if not stopper.stop and cooldown_s > 0:
            time.sleep(cooldown_s)

    save_state(state)
    logger.info("daytrade daemon stopped at cycle %d (state saved)", state["cycle"])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Intraday daytrade replay daemon")
    parser.add_argument("--sleeves", default="equities,crypto,equities_penny")
    parser.add_argument("--config", default=None, help="JSON config overrides")
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--max-cycles", type=int, default=0, help="0 = run forever")
    parser.add_argument("--refresh-data-every", type=int, default=3)
    parser.add_argument("--cooldown", type=float, default=30.0)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    return run_daemon(
        sleeves=[s.strip() for s in args.sleeves.split(",") if s.strip()],
        config_path=args.config,
        workers=args.workers,
        max_cycles=args.max_cycles,
        refresh_data_every=args.refresh_data_every,
        cooldown_s=args.cooldown,
    )


if __name__ == "__main__":
    sys.exit(main())
