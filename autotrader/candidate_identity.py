"""Freeze executable research identities and verify them against external approval."""

from hashlib import file_digest, sha256
from importlib.metadata import distribution
from pathlib import Path
from zoneinfo import TZPATH
import sys

from autotrader.config import PipelineConfig
from autotrader.execution_evidence import VERSION as EVIDENCE_VERSION, verify_result
from autotrader.journal import digest
from autotrader.scored_cohort import build_scored_cohort
from autotrader.simulator import _render_for_interval

_ROOT = Path(__file__).resolve().parents[1]
_DEPENDENCIES = ("numpy", "pandas", "scipy", "pyarrow", "exchange-calendars", "pydantic", "pydantic-core",
                 "bottleneck", "tzdata", "pytz", "python-dateutil")
_RESEARCH_MODULES = (
    "candidate_identity", "config", "data", "paper_boundary", "dataset_manifest", "execution_evidence", "instrument_sessions",
    "scored_cohort", "session_calendar", "simulator", "strategy_space", "validation_custody",
)


def _file_identity(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def runtime_identity() -> dict:
    """Measure executable source and installed dependency content independently of paths."""
    files = [_ROOT / "autotrader" / f"{module}.py" for module in _RESEARCH_MODULES]
    files.extend((_ROOT / "agent/backtest").rglob("*.py"))
    deps = {}
    for name in _DEPENDENCIES:
        package = distribution(name)
        installed = {
            str(file): _file_identity(package.locate_file(file))
            for file in package.files or ()
            if ".." not in file.parts and "__pycache__" not in file.parts
        }
        if not installed:
            raise ValueError(f"No installed dependency inventory for {name}")
        deps[name] = {"version": package.version, "files_sha256": digest(installed)}
    return {
        "version": 1, "python": sys.version, "python_sha256": _file_identity(Path(sys.executable)),
        "engine_sha256": digest({str(path.relative_to(_ROOT)): _file_identity(path) for path in files}),
        "dependencies": deps,
        "system_zones": {
            zone: next((_file_identity(Path(root) / zone) for root in TZPATH if (Path(root) / zone).is_file()), None)
            for zone in ("UTC", "America/New_York")
        },
    }


def freeze_candidate(registry, trial_id: int) -> dict:
    """Return a content-addressed approval request from an authenticated scored trial."""
    with registry.journal.read_snapshot():
        events, _ = registry.journal.verify_projections_locked()
        outcome = next((event for event in events if event["kind"] == "outcome"
                        and event["payload"].get("trial_id") == trial_id), None)
        if outcome is None or outcome["payload"]["status"] != "successful":
            raise ValueError("Frozen executable requires successful journaled evidence")
        attempt_id = outcome["attempt_id"]
        intent = next(event for event in events if event["kind"] == "intent" and event["attempt_id"] == attempt_id)
        experiment_id = outcome["experiment_id"]
        metadata = registry.journal.experiment_metadata_locked(experiment_id, require_inputs=True)
        row = registry.research_trial_locked(trial_id)
        if metadata.get("return_evidence_version") != EVIDENCE_VERSION or row["partition"] != "train":
            raise ValueError("Trial predates the frozen executable evidence policy")
        cfg = PipelineConfig.from_overrides(metadata["config"])
        cohort = build_scored_cohort(row["interval"], metadata["requested_symbols"], cfg)
        if digest(metadata["scored_cohort"]) != cohort.sha256:
            raise ValueError("Training cohort identity changed")
        source, _ = _render_for_interval(row["genome"], row["interval"], row["sleeve"], cohort=cohort)
        if sha256(source.encode()).hexdigest() != row["strategy_sha256"]:
            raise ValueError("Rendered executable differs from training")
        runtime = runtime_identity()
        if digest(runtime) != digest(metadata.get("execution_runtime")):
            raise ValueError("Execution runtime differs from training")
        dataset = metadata["dataset"]
        if not all(item["manifest"]["preapproved"] for item in dataset[row["interval"]].values()):
            raise ValueError("Frozen executable requires independently preapproved training manifests")
        identity = {
            "version": 1, "executable": source, "executable_sha256": row["strategy_sha256"],
            "runtime": runtime, "config": metadata["config"], "cohort": metadata["scored_cohort"],
            "dataset": dataset, "training_attempt": attempt_id, "training_experiment": experiment_id,
            "outcome_sha256": outcome["sha256"], "outcome_payload": outcome["payload"],
            "intent_sha256": intent["sha256"], "lineage": intent["payload"],
            "result": {key: value for key, value in row.items() if key not in {"run_dir", "trades_csv"}},
        }
        return {"identity": identity, "sha256": digest(identity)}


def verify_candidate(candidate: dict, approved_sha256: str, evidence_root: Path) -> dict:
    identity = candidate["identity"]
    if candidate["sha256"] != approved_sha256 or digest(identity) != approved_sha256:
        raise ValueError("Frozen candidate digest differs from independent approval")
    if identity["version"] != 1 or digest(identity["runtime"]) != digest(runtime_identity()):
        raise ValueError("Frozen candidate executable or dependency context changed")
    result = identity["result"]
    cfg = PipelineConfig.from_overrides(identity["config"])
    cohort = build_scored_cohort(result["interval"], list(identity["cohort"]["symbols"]), cfg)
    source, _ = _render_for_interval(result["genome"], result["interval"], result["sleeve"], cohort=cohort)
    if (source != identity["executable"] or sha256(source.encode()).hexdigest() != identity["executable_sha256"]
            or digest(identity["cohort"]) != cohort.sha256
            or identity["outcome_payload"]["execution_evidence"] != result["execution_evidence"]):
        raise ValueError("Frozen candidate source, cohort or training evidence mismatch")
    verify_result(evidence_root, {
        "scored_cohort": identity["cohort"], "config": identity["config"], "dataset": identity["dataset"],
        "return_evidence_version": EVIDENCE_VERSION,
    }, result)
    return identity


def require_exact_replay(identity: dict, *, config: dict, cohort: dict, dataset: dict) -> None:
    for key, prospective in (("config", config), ("cohort", cohort), ("dataset", dataset)):
        if digest(identity[key]) != digest(prospective):
            raise ValueError("Changed evaluation context requires a new experiment")



def main():
    import argparse
    from autotrader.journal import canonical
    from autotrader.registry import Registry

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--trial", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    registry = Registry(args.registry)
    try:
        frozen = freeze_candidate(registry, args.trial)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(canonical(frozen) + "\n")
        print(frozen["sha256"])
    finally:
        registry.close()


if __name__ == "__main__":
    main()
