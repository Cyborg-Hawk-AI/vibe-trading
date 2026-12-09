"""Explicit candidate selection and independent, offline validation."""

from __future__ import annotations

import argparse
import json
from typing import Any

from autotrader.config import PipelineConfig
from autotrader.data import describe_snapshot, load_snapshot, snapshot_for_interval
from autotrader.registry import Registry
from autotrader.simulator import (
    VALIDATION_METHODS, SimulationResult, rerun_with_validation, strategy_fingerprint,
)


def validate_candidate(registry: Registry, candidate_id: str, snapshot: str) -> dict[str, Any]:
    trial, training = registry.frozen_candidate(candidate_id)
    cfg = PipelineConfig.from_overrides(training["config"])
    sleeve, interval = trial["sleeve"], trial["interval"]
    codes = list(training["dataset"][interval])
    bounds = cfg.data.partition_bounds("validation")
    data_map = load_snapshot(snapshot_for_interval(snapshot, interval), codes, bounds=bounds)
    experiment_id = registry.start_experiment(sleeve, "validation", {
        "candidate_id": candidate_id,
        "training_experiment": trial.get("experiment_id"),
        "snapshot": snapshot,
        "dataset": describe_snapshot(data_map),
        "requested_symbols": codes,
        "config": training["config"],
        "seed": 42,
        "methodology": VALIDATION_METHODS,
    })
    try:
        fingerprint = strategy_fingerprint(trial["genome"], interval, sleeve)
        if fingerprint != trial["strategy_sha256"]:
            raise RuntimeError("Frozen strategy source differs from the current implementation")
        missing = sorted(set(codes) - data_map.keys())
        if missing:
            raise RuntimeError(f"Missing validation observations for {', '.join(missing)}")
        output = rerun_with_validation(
            trial["genome"], data_map, cfg, sleeve, interval=interval, partition="validation",
        )
    except Exception as exc:
        failure = SimulationResult(
            genome=trial["genome"], gid=trial["gid"], sleeve=sleeve, ok=False,
            partition="validation", interval=interval, error=str(exc),
        )
        registry.record_trial(experiment_id, 0, failure.to_dict(), "frozen_candidate")
        raise
    registry.record_trial(experiment_id, 0, output["metrics"], "frozen_candidate")
    return dict(output, experiment_id=experiment_id, candidate_id=candidate_id)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", help="SQLite registry used for training")
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze", help="Freeze a selected training trial")
    freeze.add_argument("trial_id", type=int)
    validate = commands.add_parser("validate", help="Evaluate a frozen candidate")
    validate.add_argument("candidate_id")
    validate.add_argument("--snapshot", required=True, help="Offline validation snapshot base name")
    args = parser.parse_args()
    registry = Registry(args.registry)
    try:
        if args.command == "freeze":
            print(registry.freeze_candidate(args.trial_id))
        else:
            print(json.dumps(validate_candidate(registry, args.candidate_id, args.snapshot),
                             indent=2, allow_nan=False))
    finally:
        registry.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
