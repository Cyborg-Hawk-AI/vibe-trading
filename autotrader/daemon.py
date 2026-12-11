"""Periodic training experiments with bounded research-only amendments.

Run with `python -m autotrader.daemon`. Each cycle persists training trials,
updates its research state, and writes a training track record.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import signal
import sys
import time
from pathlib import Path
from typing import Any

from autotrader.bootstrap import ensure_agent_path, state_dir
from autotrader.checkin import build_cycle_payload, checkin_cycle, objective_text
from autotrader.config import PipelineConfig
from autotrader.llm import capture_chat
from autotrader.optimize_loop import evolve_sleeve, prefetch_sleeves
from autotrader.registry import Registry
from autotrader.strategy_space import apply_gene_bounds, reset_gene_bounds

ensure_agent_path()

logger = logging.getLogger("autotrader.daemon")

STATE_PATH_NAME = "research_daemon_state.json"
TRACK_RECORD_NAME = "research_track_record.md"


def _state_path() -> Path:
    return state_dir() / STATE_PATH_NAME


def load_state() -> dict[str, Any]:
    path = _state_path()
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "cycle": 0,
        "amendments": {},          # cumulative validated LLM knob adjustments
        "gene_bounds": {},         # cumulative validated gene-bound focus
        "cycle_history": [],       # compact per-cycle log
    }


def save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def apply_amendments(cfg: PipelineConfig, state: dict[str, Any]) -> dict[str, Any]:
    """Apply the accumulated validated amendments to a config copy.

    Returns the overrides dict handed to worker processes so they see the
    same amended values.
    """
    amendments = state.get("amendments", {})
    overrides: dict[str, Any] = {}
    if "mutation_sigma" in amendments:
        cfg.evolution.mutation_sigma = float(amendments["mutation_sigma"])
        overrides.setdefault("evolution", {})["mutation_sigma"] = cfg.evolution.mutation_sigma
    if "population_size" in amendments:
        cfg.evolution.population_size = int(amendments["population_size"])
        overrides.setdefault("evolution", {})["population_size"] = cfg.evolution.population_size
    if "llm_proposals_per_gen" in amendments:
        cfg.evolution.llm_proposals_per_gen = int(amendments["llm_proposals_per_gen"])
        overrides.setdefault("evolution", {})["llm_proposals_per_gen"] = (
            cfg.evolution.llm_proposals_per_gen
        )
    if "equity_universe_size" in amendments:
        cfg.data.equity_universe_size = int(amendments["equity_universe_size"])
        overrides.setdefault("data", {})["equity_universe_size"] = cfg.data.equity_universe_size
    if "crypto_universe_size" in amendments:
        cfg.data.crypto_universe_size = int(amendments["crypto_universe_size"])
        overrides.setdefault("data", {})["crypto_universe_size"] = cfg.data.crypto_universe_size
    if "penny_universe_size" in amendments:
        # Floor at 5: size 0 empties the sleeve and every cycle raises
        # "No snapshot data for sleeve 'equities_penny'".
        cfg.data.penny_universe_size = max(5, int(amendments["penny_universe_size"]))
        overrides.setdefault("data", {})["penny_universe_size"] = cfg.data.penny_universe_size

    reset_gene_bounds()
    if state.get("gene_bounds"):
        apply_gene_bounds(state["gene_bounds"])
    return overrides


def merge_amendments(state: dict[str, Any], new: dict[str, Any]) -> None:
    """Fold a freshly validated amendment proposal into central state."""
    if not new:
        return
    bounds = new.pop("gene_bounds", None)
    notes = new.pop("notes", None)
    new.pop("focus_failures", None)  # informational; diagnostics drive the bias
    state.setdefault("amendments", {}).update(new)
    # Never persist a penny universe size that empties the sleeve.
    am = state["amendments"]
    if "penny_universe_size" in am:
        am["penny_universe_size"] = max(5, int(am["penny_universe_size"]))
    if bounds:
        state.setdefault("gene_bounds", {}).update(bounds)
    if notes:
        state["last_llm_notes"] = notes


def write_track_record(cfg: PipelineConfig, state: dict[str, Any], filename: str) -> Path:
    start, end = cfg.data.partition_bounds("train")
    lines = ["# Training track record", "", f"Training observations from {start} through {end} (exclusive).", ""]
    for entry in state.get("cycle_history", [])[-10:]:
        pass_rate = entry["best_train_pass"]
        score = f"{pass_rate:.1%}" if pass_rate is not None else "unavailable"
        lines.append(
            f"- Cycle {entry['cycle']} ({entry['when']}) · best training pass rate {score} · "
            f"{entry['amendments_accepted']} amendments accepted"
        )
    path = state_dir() / filename
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class _StopFlag:
    def __init__(self) -> None:
        self.stop = False

    def install(self) -> None:
        signal.signal(signal.SIGINT, self._handle)
        signal.signal(signal.SIGTERM, self._handle)

    def _handle(self, signum: int, _frame: Any) -> None:
        logger.info("received signal %s — finishing this cycle then stopping", signum)
        self.stop = True


def run_daemon(
    *,
    sleeves: list[str],
    config_path: str | None = None,
    snapshot: str = "daemon",
    workers: int = 0,
    max_cycles: int = 0,
    refresh_data_every: int = 5,
    cooldown_s: float = 30.0,
) -> int:
    state = load_state()
    stopper = _StopFlag()
    stopper.install()
    logger.info(
        "daemon starting at cycle %d (sleeves=%s, snapshot=%s). Ctrl-C to stop.",
        state["cycle"], sleeves, snapshot,
    )

    while not stopper.stop:
        cycle = state["cycle"]
        cfg = PipelineConfig.load(config_path)
        apply_amendments(cfg, state)

        # Refresh the frozen snapshot periodically so the search keeps
        # seeing recent market structure (cycle 0 always fetches).
        if cycle % max(refresh_data_every, 1) == 0:
            try:
                prefetch_sleeves(sleeves, cfg, snapshot=snapshot)
            except Exception as exc:  # noqa: BLE001 — offline cycles reuse the last snapshot
                logger.warning("prefetch failed (%s); reusing existing snapshot", exc)

        registry = Registry()
        summaries: dict[str, Any] = {}
        try:
            for sleeve in sleeves:
                if stopper.stop:
                    break
                try:
                    summaries[sleeve] = evolve_sleeve(
                        sleeve, cfg, registry,
                        snapshot=snapshot, workers=workers,
                    )
                except Exception:  # noqa: BLE001 — one bad sleeve must not kill the nightly loop
                    if stopper.stop:
                        break
                    logger.exception("[%s] sleeve failed this cycle; continuing", sleeve)
        finally:
            registry.export_json(state_dir() / "registry_export.json")

        if stopper.stop:
            registry.close()
            break

        # Cycle-level check-in: full results to Kimi/Bedrock, amendments back.
        cohort_summaries = [
            cohort for summary in summaries.values()
            for cohort in (summary.get("cohorts") or {"single": summary}).values()
            if "experiment_id" in cohort
        ]
        all_results = []
        accepted = {}
        if len(cohort_summaries) == 1:
            summary = cohort_summaries[0]
            all_results = [summary["best_ever"]] if summary.get("best_ever") else []
            experiment_ids = [summary["experiment_id"]]
            with capture_chat(lambda event: registry.journal.append(
                None, "llm_response", dict(event, experiment_ids=experiment_ids, cycle=cycle),
            )):
                record = checkin_cycle(
                    cfg,
                    build_cycle_payload(
                        "+".join(sleeves), cycle, all_results, {},
                        summary.get("leaderboard", []),
                        objective=objective_text(cfg),
                    ),
                )
            accepted = dict(record.get("amendments", {}))  # validated by checkin_cycle
            merge_amendments(state, dict(accepted))

        best_train = max((r["train_pass_rate"] for r in all_results), default=None)
        state["cycle_history"] = (state.get("cycle_history", []) + [{
            "cycle": cycle,
            "when": f"{dt.datetime.now():%Y-%m-%d %H:%M}",
            "best_train_pass": best_train,
            "amendments_accepted": len(accepted),
        }])[-100:]
        state["cycle"] = cycle + 1
        save_state(state)
        report = write_track_record(cfg, state, TRACK_RECORD_NAME)
        registry.close()
        logger.info("Training cycle %d done. Report: %s", cycle, report)

        if max_cycles and state["cycle"] >= max_cycles:
            logger.info("reached --max-cycles=%d; stopping", max_cycles)
            break
        if not stopper.stop and cooldown_s > 0:
            time.sleep(cooldown_s)

    save_state(state)
    logger.info("daemon stopped at cycle %d (state saved)", state["cycle"])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Autotrader autonomous daemon")
    parser.add_argument("--sleeves", default="equities,crypto,equities_penny")
    parser.add_argument("--config", default=None, help="JSON config overrides")
    parser.add_argument("--snapshot", default="daemon")
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--max-cycles", type=int, default=0, help="0 = run forever")
    parser.add_argument("--refresh-data-every", type=int, default=5)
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
        snapshot=args.snapshot,
        workers=args.workers,
        max_cycles=args.max_cycles,
        refresh_data_every=args.refresh_data_every,
        cooldown_s=args.cooldown,
    )


if __name__ == "__main__":
    sys.exit(main())
