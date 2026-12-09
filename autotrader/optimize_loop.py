"""Mutation & nuance-tracking loop (Pillar 2).

Evolutionary search over strategy genomes, per sleeve:

  1. Seed a population of random genomes (clamped to risk bounds).
  2. Evaluate every genome with the deterministic simulator (parallel across
     local CPU cores) — fitness is scored on TRAIN windows only.
  3. Diagnose losing trades of the top performers into the failure taxonomy.
  4. Breed the next generation: elites survive; children come from
     tournament-selected parents via crossover + diagnostic-biased Gaussian
     mutation; an optional LLM proposes a few structural variants which are
     validated through the exact same simulator.
  5. Append the training trials to the registry for explicit candidate selection.

CLI:
    python -m autotrader.optimize_loop --sleeves equities,crypto \
        --generations 10 --population 24 [--config overrides.json] [--offline]
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import multiprocessing
import random
import sys
import time
from concurrent.futures import CancelledError, ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from copy import deepcopy
from typing import Any

from autotrader.bootstrap import ensure_agent_path, runs_dir, state_dir
from autotrader.config import PipelineConfig
from autotrader.data import describe_snapshot, prefetch, restrict_snapshot, snapshot_for_interval
from autotrader.dataset_manifest import load_manifested_snapshot
from autotrader.diagnostics import diagnose, llm_memo, merge_reports
from autotrader.llm import capture_chat, chat, extract_json_block, redact_evidence
from autotrader.registry import Registry
from autotrader.scored_cohort import ScoredCohort, build_scored_cohort
from autotrader.simulator import SimulationResult, genome_interval, simulate_genome
from autotrader.strategy_space import (
    GENE_SPACE,
    TIMEFRAMES,
    clamp_to_risk_bounds,
    crossover,
    genome_id,
    mutate,
    random_genome,
)
from autotrader.universe import get_universe

ensure_agent_path()

logger = logging.getLogger("autotrader.optimize")

# Module-level so ProcessPoolExecutor workers can be handed picklable args.
_WORKER_STATE: dict[str, Any] = {}

SLEEVE_SEED_OFFSET = {"equities": 0, "crypto": 1, "equities_penny": 2}


def sleeve_codes(sleeve: str, cfg: PipelineConfig) -> list[str]:
    """Universe slice for a sleeve."""
    if sleeve == "equities":
        return get_universe(cfg.data.equity_universe, cfg.data.equity_universe_size)
    if sleeve == "equities_penny":
        return get_universe(cfg.data.penny_universe, cfg.data.penny_universe_size)
    if sleeve == "crypto":
        return get_universe(cfg.data.crypto_universe, cfg.data.crypto_universe_size)
    raise ValueError(f"unknown sleeve {sleeve!r}")


def _init_worker(
    data_maps: dict[str, dict[str, Any]], cfg_dict: dict[str, Any], sleeve: str,
    artifact_root=None, cohort: ScoredCohort | None = None, evidence_request=None, expected_runtime=None,
) -> None:
    """Receive the same restricted snapshot and validated config as serial runs."""
    if expected_runtime is not None:
        from autotrader.candidate_identity import runtime_identity

        if runtime_identity() != expected_runtime:
            raise ValueError("Worker executable context differs from declared training runtime")
    if artifact_root is not None:
        from autotrader import bootstrap

        bootstrap.RUNS_ROOT = artifact_root
    cfg = PipelineConfig.from_overrides(cfg_dict)
    bounds = cfg.data.partition_bounds("train")
    restricted = {interval: restrict_snapshot(dm, bounds) for interval, dm in data_maps.items()}
    _WORKER_STATE.update(cfg=cfg, sleeve=sleeve, data_maps=restricted, cohort=cohort, evidence_request=evidence_request)


def _load_interval_snapshots(
    snapshot: str,
    codes: list[str],
    cfg: PipelineConfig,
    *,
    sleeve: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict]]:
    """Load and verify the predeclared data for every requested training interval."""
    bounds = cfg.data.partition_bounds("train")
    maps, manifests = {}, {}
    for interval in cfg.data.intervals:
        maps[interval], manifests[interval] = load_manifested_snapshot(
            snapshot_for_interval(snapshot, interval), sleeve, interval, codes, bounds,
        )
    return maps, manifests


def _training_data_for_genome(
    genome: dict[str, Any],
    data_maps: dict[str, dict[str, Any]],
    cfg: PipelineConfig,
    sleeve: str,
) -> tuple[str, dict[str, Any]]:
    interval = genome_interval(genome, cfg.data.intervals)
    data_map = restrict_snapshot(
        data_maps.get(interval, {}), cfg.data.partition_bounds("train")
    )
    return interval, data_map


def _eval_genome(
    genome: dict[str, Any],
    data_maps: dict[str, dict[str, Any]],
    cfg: PipelineConfig,
    sleeve: str,
    cohort: ScoredCohort | None = None,
    evidence_request=None,
) -> SimulationResult:
    """Evaluate one genome using training data only."""
    interval, data_map = _training_data_for_genome(
        genome, data_maps, cfg, sleeve
    )

    result = simulate_genome(
        genome,
        data_map,
        cfg,
        sleeve,
        interval=interval,
        partition="train",
        cohort=cohort,
        evidence_request=evidence_request,
    )
    result.computation_failed = evidence_request is not None and not result.execution_evidence and not result.ok
    return result

def _eval_worker(genome: dict[str, Any]) -> dict[str, Any]:
    result = _eval_genome(
        genome, _WORKER_STATE["data_maps"], _WORKER_STATE["cfg"], _WORKER_STATE["sleeve"],
        _WORKER_STATE["cohort"], _WORKER_STATE["evidence_request"],
    )
    return result.to_dict()


def _result_from_dict(d: dict[str, Any]) -> SimulationResult:
    from autotrader.simulator import AnomalyEvent, WindowResult

    d = dict(d)
    d.pop("fitness", None)
    d["windows"] = [WindowResult(**w) for w in (d.get("windows") or [])]
    d["anomalies"] = [AnomalyEvent(**a) for a in d.get("anomalies", [])]
    return SimulationResult(**d)


def llm_propose_genomes(
    cfg: PipelineConfig,
    leaderboard: list[dict[str, Any]],
    failure_counts: dict[str, int],
    n: int,
    rng: random.Random,
) -> list[tuple[dict[str, Any], str]]:
    """Ask the LLM for structural genome variants; fall back to random."""
    if n <= 0:
        return []
    fallback = [
        (clamp_to_risk_bounds(random_genome(rng), cfg), "llm_random_fallback") for _ in range(n)
    ]
    if not cfg.llm.available:
        return fallback
    space_desc = {
        name: {"low": lo, "high": hi, "type": {"f": "float", "i": "int", "b": "0/1"}[k]}
        for name, (lo, hi, k) in GENE_SPACE.items()
    }

    reply = chat(
        cfg.llm,
        system=(
            "You are a quantitative strategy designer. Given a parameter "
            "space, the current best genomes, and a failure-mode histogram, "
            "propose new parameter combinations that explore structurally "
            "different regions (different gate combinations, different "
            "holding horizons) while counteracting the dominant failures. "
            f"Reply with ONLY a JSON array of {n} objects, each containing "
            "every parameter name with a value inside its bounds."
        ),
        user=json.dumps(
            {
                "space": space_desc,
                "top_genomes": leaderboard,
                "failure_counts": failure_counts,
            }
        ),
        max_tokens=1800,
    )
    parsed = extract_json_block(reply or "")
    if not isinstance(parsed, list):
        return fallback
    proposals: list[tuple[dict[str, Any], str]] = []
    for item in parsed[:n]:
        if not isinstance(item, dict):
            continue
        try:
            genome = {
                name: float(item[name]) for name in GENE_SPACE if name in item
            }
            if len(genome) != len(GENE_SPACE) or not all(map(math.isfinite, genome.values())):
                continue
            from autotrader.strategy_space import _cast, _repair

            genome = _repair({k: _cast(k, v) for k, v in genome.items()})
            proposals.append((clamp_to_risk_bounds(genome, cfg), "llm_proposal"))
        except (TypeError, ValueError, KeyError):
            continue
    while len(proposals) < n:
        proposals.append(fallback[len(proposals)])
    return proposals


def prefetch_sleeves(
    sleeves: list[str], cfg: PipelineConfig, *, snapshot: str = "default"
) -> None:
    """Prefetch OHLCV snapshots for every sleeve and configured interval."""
    start, end = cfg.data.partition_bounds("train")
    for sleeve in sleeves:
        codes = sleeve_codes(sleeve, cfg)
        for interval in cfg.data.intervals:
            summary = prefetch(
                codes, start, end,
                snapshot=snapshot_for_interval(snapshot, interval),
                interval=interval, source=cfg.data.source,
            )
            logger.info("[%s/%s] prefetch: %s", sleeve, interval, summary)


def _evaluate_population(
    registry, experiment_id, generation, population, data_maps, cfg, sleeve, pool, cohort=None, evidence_request=None,
) -> list[SimulationResult]:
    proposals = [
        (genome, origin, parent, genome_interval(genome, cfg.data.intervals))
        for genome, origin, parent in population
    ]
    attempt_ids = registry.journal.prepare_generation(
        experiment_id, generation, proposals, cfg.evolution.population_size,
    )
    genomes = [genome for genome, _, _, _ in proposals[:len(attempt_ids)]]
    results = [None] * len(genomes)
    if pool is None:
        for slot, (attempt_id, genome) in enumerate(zip(attempt_ids, genomes, strict=True)):
            registry.journal.dispatch(attempt_id)
            registry.journal.submitted(attempt_id)
            try:
                result = _eval_genome(genome, data_maps, cfg, sleeve, cohort, evidence_request)
            except Exception as exc:
                registry.journal.outcome(attempt_id, "failed", error=type(exc).__name__)
                raise
            registry.record_attempt_result(attempt_id, result.to_dict())
            results[slot] = result
        return results

    futures = {}
    first_error = None
    for slot, (attempt_id, genome) in enumerate(zip(attempt_ids, genomes, strict=True)):
        registry.journal.dispatch(attempt_id)
        try:
            futures[pool.submit(_eval_worker, genome)] = slot
        except Exception as exc:
            status = "interrupted" if isinstance(exc, BrokenProcessPool) else "failed"
            registry.journal.outcome(attempt_id, status, error=type(exc).__name__)
            first_error = exc
            break
        registry.journal.submitted(attempt_id)
    for future in as_completed(futures):
        slot = futures[future]
        attempt_id = attempt_ids[slot]
        try:
            result = _result_from_dict(future.result())
        except (BrokenProcessPool, CancelledError) as exc:
            registry.journal.outcome(attempt_id, "interrupted", error=type(exc).__name__)
            first_error = first_error or exc
        except Exception as exc:
            registry.journal.outcome(attempt_id, "failed", error=type(exc).__name__)
            first_error = first_error or exc
        else:
            registry.record_attempt_result(attempt_id, result.to_dict())
            results[slot] = result
    if first_error is not None:
        raise first_error
    return results


def evolve_sleeve(
    sleeve: str,
    cfg: PipelineConfig,
    registry: Registry,
    *,
    snapshot: str = "default",
    workers: int = 0,
) -> dict[str, Any]:
    """Run an independent population for each configured timeframe."""
    cfg.validate()
    if len(cfg.data.intervals) == 1:
        return _evolve_cohort(sleeve, cfg, registry, snapshot=snapshot, workers=workers)
    cohorts = {}
    for interval in cfg.data.intervals:
        interval_cfg = deepcopy(cfg)
        interval_cfg.data.intervals = (interval,)
        cohorts[interval] = _evolve_cohort(sleeve, interval_cfg, registry, snapshot=snapshot, workers=workers)
    return {
        "sleeve": sleeve, "cohorts": cohorts, "generations": cfg.evolution.generations,
        "best_ever": None, "leaderboard": [], "gate_passers": [],
    }


def _evolve_cohort(
    sleeve: str,
    cfg: PipelineConfig,
    registry: Registry,
    *,
    snapshot: str = "default",
    workers: int = 0,
) -> dict[str, Any]:
    """Run one independent training experiment."""
    cfg.validate()
    seed = cfg.evolution.seed + SLEEVE_SEED_OFFSET[sleeve]
    rng = random.Random(seed)
    codes = sleeve_codes(sleeve, cfg)
    if not codes:
        return {
            "sleeve": sleeve, "skipped": True, "reason": "empty_universe",
            "gate_passers": [], "best_ever": None, "generations": 0,
        }

    effective = cfg.to_dict()
    evaluation_config = {
        section: effective[section]
        for section in ("capital", "friction", "gate", "daytrade_gate", "risk", "data")
    }
    interval, = cfg.data.intervals
    cohort = build_scored_cohort(interval, codes, cfg)
    timeframe = TIMEFRAMES.index(interval)

    def pin_timeframe(proposals):
        return [(dict(genome, timeframe=timeframe), origin, parent) for genome, origin, parent in proposals]

    from autotrader.candidate_identity import runtime_identity

    runtime = runtime_identity()
    evaluation_cfg = PipelineConfig.from_overrides(evaluation_config)
    experiment_id = registry.start_experiment(sleeve, "train", {
        "snapshot": snapshot,
        "requested_symbols": codes,
        "config": evaluation_config,
        "evolution": effective["evolution"],
        "gene_space": GENE_SPACE,
        "llm": redact_evidence({
            "disabled": cfg.llm.disabled, "model": cfg.llm.model, "providers": cfg.llm.provider_order,
        }, cfg.llm.api_key),
        "seed": seed,
        "methodology": "common scored cohort, mark-only terminal valuation",
        "scored_cohort": cohort.specification,
        "return_evidence_version": 2,
        "execution_runtime": runtime,
    })
    pool = None
    completed = False
    from autotrader.checkin import build_cycle_payload, checkin_cycle, objective_text

    try:
        data_maps, manifests = _load_interval_snapshots(snapshot, codes, cfg, sleeve=sleeve)
        cohort.require_observations(data_maps[interval])
        dataset = {
            interval: {
                code: {**entry, "manifest": manifests[interval], "cohort_sha256": cohort.sha256}
                for code, entry in describe_snapshot(data_maps[interval]).items()
            },
        }
        registry.record_experiment_inputs(experiment_id, dataset)
        evidence_request = (registry.evidence_root, evaluation_config, dataset)
        ev = cfg.evolution
        population = pin_timeframe([
            (clamp_to_risk_bounds(random_genome(rng), cfg), "seed", None)
            for _ in range(ev.population_size)
        ])
        if workers > 1:
            pool = ProcessPoolExecutor(
                max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                initializer=_init_worker,
                initargs=(data_maps, evaluation_config, sleeve, runs_dir(), cohort, evidence_request, runtime),
            )

        best_ever = None
        with capture_chat(lambda event: registry.journal.append(experiment_id, "llm_response", event)):
            for gen in range(ev.generations):
                t0 = time.time()
                results = _evaluate_population(
                    registry, experiment_id, gen, population, data_maps, evaluation_cfg, sleeve, pool, cohort, evidence_request,
                )
                genomes = [genome for genome, _, _ in population[:len(results)]]
                scored = sorted(zip(genomes, results), key=lambda pair: pair[1].fitness(), reverse=True)
                _, best = scored[0]
                if best.ok and (best_ever is None or best.fitness() > best_ever.fitness()):
                    best_ever = best

                scored_frames = {code: frame.iloc[cohort.lead:] for code, frame in data_maps[interval].items()}
                reports = [
                    diagnose(result.trades_csv, scored_frames)
                    for _, result in scored[:max(len(scored) // 2, 1)]
                    if result.ok and result.trades_csv
                ]
                gen_report = merge_reports(reports)

                attribution: dict[str, Any] = {"attributions": [], "gene_bias": {}}
                if best.ok and best.trades_csv:
                    try:
                        from autotrader.attribution import attribute_run

                        attribution = attribute_run(
                            best.trades_csv, scored_frames, cfg, include_news=False,
                        )
                    except Exception:
                        logger.exception("[%s] training attribution failed", sleeve)

                checkin = checkin_cycle(cfg, build_cycle_payload(
                    sleeve, gen, [r.to_dict() for _, r in scored], gen_report.failure_counts,
                    [], attribution["attributions"], objective=objective_text(cfg),
                ))
                memo = checkin["memo"] or llm_memo(gen_report, cfg.llm, sleeve=sleeve, generation=gen)
                registry.record_research_generation(
                    experiment_id, gen, best.gid,
                    {"failures": gen_report.to_dict(), "attribution": attribution}, memo,
                )
                logger.info(
                    "[%s] gen %d/%d best training fitness=%s failures=%s (%.1fs)",
                    sleeve, gen + 1, ev.generations, best.fitness(),
                    gen_report.failure_counts, time.time() - t0,
                )
                if gen == ev.generations - 1:
                    break

                leaderboard = [
                    {"genome": genome, "fitness": result.fitness()}
                    for genome, result in scored[:5] if result.ok
                ]
                llm_children = llm_propose_genomes(
                    cfg, leaderboard, gen_report.failure_counts, ev.llm_proposals_per_gen, rng,
                )

                def tournament() -> dict[str, Any]:
                    contenders = rng.sample(scored, min(ev.tournament_size, len(scored)))
                    return max(contenders, key=lambda pair: pair[1].fitness())[0]

                next_pop = [(g, "elite", genome_id(g)) for g, _ in scored[:ev.elite_keep]]
                next_pop.extend((g, origin, None) for g, origin in llm_children)
                next_pop.extend(
                    (clamp_to_risk_bounds(random_genome(rng), cfg), "exploration", None)
                    for _ in range(max(2, int(ev.population_size * 0.15)))
                )
                while len(next_pop) < ev.population_size:
                    parent = tournament()
                    child = mutate(crossover(parent, tournament(), rng), rng, ev.mutation_sigma)
                    next_pop.append((clamp_to_risk_bounds(child, cfg), "mutation", genome_id(parent)))
                population = pin_timeframe(next_pop)
        registry.journal.finish(experiment_id, "completed")
        completed = True
    except BaseException as exc:
        status = "interrupted" if isinstance(exc, (KeyboardInterrupt, SystemExit, BrokenProcessPool)) else "failed"
        registry.journal.finish(experiment_id, status, reason=type(exc).__name__)
        raise
    finally:
        if pool is not None:
            pool.shutdown(wait=completed, cancel_futures=not completed)

    return {
        "sleeve": sleeve,
        "generations": ev.generations,
        "experiment_id": experiment_id,
        "scored_cohort": cohort.specification,
        "accounting": registry.journal.accounting(experiment_id),
        "gate_passers": [],
        "best_ever": best_ever.to_dict() if best_ever else None,
        "leaderboard": registry.research_leaderboard(sleeve, experiment_id=experiment_id),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Autotrader mutation/optimization loop")
    parser.add_argument("--sleeves", default="equities,crypto")
    parser.add_argument("--generations", type=int, default=None)
    parser.add_argument("--population", type=int, default=None)
    parser.add_argument("--workers", type=int, default=0,
                        help="parallel eval processes (0 = in-process serial)")
    parser.add_argument("--config", default=None, help="JSON overrides file")
    parser.add_argument("--snapshot", default="default")
    parser.add_argument("--prefetch", action="store_true",
                        help="fetch/refresh the data snapshot before evolving")
    parser.add_argument("--offline", action="store_true",
                        help="disable LLM calls even if a key is configured")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )

    cfg = PipelineConfig.load(args.config)
    if args.generations is not None:
        cfg.evolution.generations = args.generations
    if args.population is not None:
        cfg.evolution.population_size = args.population
    if args.offline:
        cfg.llm.disabled = True
    cfg.validate()

    sleeves = [s.strip() for s in args.sleeves.split(",") if s.strip()]

    if args.prefetch:
        prefetch_sleeves(sleeves, cfg, snapshot=args.snapshot)

    registry = Registry()
    overall: dict[str, Any] = {}
    for sleeve in sleeves:
        overall[sleeve] = evolve_sleeve(
            sleeve, cfg, registry,
            snapshot=args.snapshot, workers=args.workers,
        )

    report_path = state_dir() / "last_run_summary.json"
    report_path.write_text(json.dumps(overall, indent=2, default=str), encoding="utf-8")
    registry.export_json(state_dir() / "registry_export.json")
    registry.close()

    for sleeve, summary in overall.items():
        best = summary["best_ever"] or {}
        print(f"\n=== {sleeve} ===")
        print(f"training experiment {summary.get('experiment_id', 'skipped')}")
        if best:
            print(
                f"best-so-far gid={best['gid']} "
                f"train_pass={best['train_pass_rate']:.2%} "
                f"total_ret={best['total_return']:.2%} mdd={best['max_drawdown']:.2%}"
            )
    print(f"\nSummary: {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
