"""Freeze executable research identities and verify them against external approval."""

from hashlib import file_digest, sha256
from importlib.metadata import distribution
from pathlib import Path
from zoneinfo import TZPATH
import ast
import json
import os
import re
import site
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


def runtime_identity_v1() -> dict:
    """Historical (version 1) measurement retained to audit existing records.

    Version 1 hashed each distribution's installer inventory, so installer
    metadata (INSTALLER, REQUESTED, RECORD and path-bearing script hashes)
    changed the identity without any executable change. It also covered only a
    fixed module subset and ignored files absent from RECORD.
    """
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


# Version 2 identity -----------------------------------------------------

IDENTITY_VERSION = 2
RUNTIME_VERSION = 2
#: Decision-relevant research entry points. Their transitive first-party imports are covered.
_ENGINE_ROOTS = (
    "autotrader/candidate_identity.py", "autotrader/validation_custody.py", "autotrader/optimize_loop.py",
    "autotrader/registry.py", "autotrader/journal.py", "autotrader/simulator.py", "autotrader/strategy_space.py",
    "autotrader/scored_cohort.py", "autotrader/execution_evidence.py", "autotrader/config.py", "autotrader/data.py",
    "autotrader/dataset_manifest.py", "autotrader/paper_boundary.py", "autotrader/session_calendar.py",
    "autotrader/instrument_sessions.py", "autotrader/diagnostics.py",
)
#: Dependency declarations that determine the approved environment.
_DECLARATIONS = ("pyproject.toml", "requirements-lock.txt", "autotrader/requirements.txt", "agent/requirements.txt")
_DEPENDENCIES_V2 = _DEPENDENCIES + ("cryptography",)
#: Process settings that can change numerical results or ordering. Values are not secrets.
_RUNTIME_ENVIRONMENT = ("TZ", "PYTHONHASHSEED", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                        "NUMEXPR_NUM_THREADS", "AUTOTRADER_LLM_DISABLE")
#: Installer bookkeeping that never executes. Every other installed file is payload.
_INCIDENTAL_METADATA = frozenset({"INSTALLER", "REQUESTED", "RECORD", "direct_url.json"})
_PACKAGE_ROOTS = {"autotrader": _ROOT / "autotrader", "backtest": _ROOT / "agent" / "backtest",
                  "src": _ROOT / "agent" / "src"}


def _module_file(name: str) -> list[Path]:
    """Files executed when importing a first-party module (package initializers included)."""
    parts = name.split(".")
    base = _PACKAGE_ROOTS.get(parts[0])
    if base is None:
        return []
    found = []
    path = base
    for part in parts[1:]:
        init = path / "__init__.py"
        if init.is_file():
            found.append(init)
        path = path / part
    for candidate in (path.with_suffix(".py"), path / "__init__.py"):
        if candidate.is_file():
            found.append(candidate)
            break
    return found


def _module_name(path: Path) -> str:
    for prefix, base in _PACKAGE_ROOTS.items():
        if path.is_relative_to(base):
            relative = path.relative_to(base).with_suffix("")
            parts = [prefix, *relative.parts]
            return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
    raise ValueError(f"Not a first-party module: {path}")


def engine_files() -> list[Path]:
    """Transitive first-party import closure of the research entry points plus the backtest engine."""
    pending = [_ROOT / item for item in _ENGINE_ROOTS]
    pending.extend(sorted((_ROOT / "agent" / "backtest").rglob("*.py")))
    seen: set[Path] = set()
    while pending:
        path = pending.pop()
        if path in seen or "tests" in path.relative_to(_ROOT).parts or "__pycache__" in path.parts:
            continue
        seen.add(path)
        package = _module_name(path).rsplit(".", 0 if path.name == "__init__.py" else 1)[0]
        for node in ast.walk(ast.parse(path.read_bytes(), str(path))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    anchor = package.split(".")
                    anchor = anchor[:len(anchor) - node.level + 1]
                    stem = ".".join(anchor + ([node.module] if node.module else []))
                else:
                    stem = node.module or ""
                names = [stem] + [f"{stem}.{alias.name}" for alias in node.names]
            for name in names:
                pending.extend(_module_file(name))
    return sorted(seen)


def _distribution_payload(name: str, package=None) -> dict:
    """Hash every importable file a distribution places on disk, not only its RECORD inventory."""
    package = package or distribution(name)
    root = Path(package.locate_file(""))
    tops, metadata = set(), {}
    for file in package.files or ():
        if ".." in file.parts:
            continue  # console scripts outside site-packages are not imported by research code
        if file.parts[0].endswith(".dist-info"):
            if file.name not in _INCIDENTAL_METADATA and "__pycache__" not in file.parts:
                metadata[str(file)] = _file_identity(package.locate_file(file))
        else:
            tops.add(file.parts[0])
    payload = {}
    for top in sorted(tops):
        path = root / top
        members = [path] if path.is_file() else sorted(item for item in path.rglob("*") if item.is_file())
        for member in members:
            if "__pycache__" not in member.parts:
                payload[str(member.relative_to(root))] = _file_identity(member)
    if not payload:
        raise ValueError(f"No installed dependency payload for {name}")
    return {"version": package.version, "payload_sha256": digest(payload), "metadata_sha256": digest(metadata),
            "files": len(payload)}


def _startup_hooks() -> str:
    """Interpreter start-up code (.pth hooks, site/user customization) that runs before research code."""
    from importlib.util import find_spec

    hooks: dict[str, list[str]] = {}
    for directory in [*site.getsitepackages(), site.getusersitepackages()]:
        base = Path(directory)
        for item in sorted(base.glob("*.pth")) if base.is_dir() else []:
            hooks.setdefault(item.name, []).append(_file_identity(item))
    for module in ("sitecustomize", "usercustomize"):
        spec = find_spec(module)
        if spec is not None and spec.origin and Path(spec.origin).is_file():
            hooks.setdefault(module, []).append(_file_identity(Path(spec.origin)))
    return digest({name: sorted(values) for name, values in hooks.items()})


def runtime_identity_v2() -> dict:
    """Content identity of everything that can change research behavior, independent of install paths."""
    files = engine_files()
    return {
        "version": RUNTIME_VERSION,
        "python": sys.version, "python_sha256": _file_identity(Path(sys.executable)),
        "interpreter": {
            "implementation": sys.implementation.name, "byteorder": sys.byteorder, "maxsize": sys.maxsize,
            "float_repr_style": sys.float_repr_style, "optimize": sys.flags.optimize,
            "hash_randomization": sys.flags.hash_randomization,
            # utf8_mode is excluded: locale coercion sets it differently in spawned workers of one
            # run, and research I/O declares its encodings explicitly.
        },
        "environment": {name: os.environ.get(name) for name in _RUNTIME_ENVIRONMENT},
        "engine": {str(path.relative_to(_ROOT)): _file_identity(path) for path in files},
        "engine_sha256": digest({str(path.relative_to(_ROOT)): _file_identity(path) for path in files}),
        "declarations": {item: _file_identity(_ROOT / item) for item in _DECLARATIONS},
        "dependencies": {name: _distribution_payload(name) for name in _DEPENDENCIES_V2},
        "startup_hooks_sha256": _startup_hooks(),
        "system_zones": {
            zone: next((_file_identity(Path(root) / zone) for root in TZPATH if (Path(root) / zone).is_file()), None)
            for zone in ("UTC", "America/New_York")
        },
    }


def runtime_identity() -> dict:
    """Current runtime identity (version 2)."""
    return runtime_identity_v2()


def runtime_differences(expected: dict, actual: dict) -> list[str]:
    """Name the executable components that differ (for denial messages and audit only)."""
    if expected.get("version") != actual.get("version"):
        return ["runtime identity version"]
    changed = [key for key in ("python", "python_sha256", "interpreter", "environment", "engine_sha256",
                               "declarations", "startup_hooks_sha256", "system_zones")
               if digest(expected.get(key)) != digest(actual.get(key))]
    for name in sorted(set(expected.get("dependencies", {})) | set(actual.get("dependencies", {}))):
        if digest(expected.get("dependencies", {}).get(name)) != digest(actual.get("dependencies", {}).get(name)):
            changed.append(f"dependency:{name}")
    return changed


# Evaluation clock ---------------------------------------------------------

_PARAMS = re.compile(r'^PARAMS_JSON = """(.*?)"""$', re.MULTILINE | re.DOTALL)
_CLOCK_KEYS = ("cohort_lead_bars", "cohort_exit_bars")


def _split_params(source: str) -> tuple[str, dict]:
    matches = _PARAMS.findall(source)
    if len(matches) != 1:
        raise ValueError("Executable must declare exactly one parameter block")
    return _PARAMS.sub('PARAMS_JSON = """"""', source), json.loads(matches[0])


def evaluation_clock(cohort) -> dict:
    """The exact scheduling an approved evaluation applies, derived only from its cohort."""
    exits = [int(bar) for bar in cohort.exits]
    if (type(cohort.lead) is not int or not 0 < cohort.lead < len(cohort.labels) or exits != sorted(set(exits))
            or any(not cohort.lead <= bar < len(cohort.labels) for bar in exits)):
        raise ValueError("Evaluation cohort has an invalid lead-in or scheduled exits")
    return {"cohort_sha256": cohort.sha256, "lead_bars": cohort.lead, "exit_bars": exits,
            "scheduled_exit_opens": cohort.specification["scheduled_exit_opens"]}


def bind_evaluation_executable(identity: dict, cohort) -> tuple[str, dict]:
    """Render the frozen strategy for a signed cohort; only its clock parameters may differ.

    The rendered bytes are the only carrier of scheduling. Any change other than
    the approved cohort's lead-in and scheduled exits is refused.
    """
    from autotrader.simulator import warmup_bars

    result = identity["result"]
    clock = evaluation_clock(cohort)
    if cohort.interval != result["interval"] or list(cohort.symbols) != list(identity["cohort"]["symbols"]):
        raise ValueError("Evaluation context is incompatible with the frozen candidate")
    if warmup_bars(result["genome"]) > cohort.lead:
        raise ValueError("Insufficient approved lead-in for the frozen candidate")
    source, _ = _render_for_interval(result["genome"], result["interval"], result["sleeve"], cohort=cohort)
    frozen_body, frozen_params = _split_params(identity["executable"])
    body, params = _split_params(source)
    if body != frozen_body or {k: v for k, v in params.items() if k not in _CLOCK_KEYS} != {
            k: v for k, v in frozen_params.items() if k not in _CLOCK_KEYS}:
        raise ValueError("Evaluation executable differs from the frozen candidate beyond its approved clock")
    if (params.get("cohort_lead_bars"), params.get("cohort_exit_bars")) != (clock["lead_bars"], clock["exit_bars"]):
        raise ValueError("Evaluation executable does not carry the approved clock")
    clock["executable_sha256"] = sha256(source.encode()).hexdigest()
    return source, clock


def is_managed_trial(result: dict, metadata: dict) -> bool:
    """A managed trial ran on its experiment's predeclared scored cohort with retained evidence.

    Legacy ``simulate_genome(cohort=None)`` outputs and historical uncohorted rows fail this test.
    """
    cohort = metadata.get("scored_cohort")
    return (isinstance(cohort, dict) and isinstance(result.get("scored_cohort"), dict)
            and result["scored_cohort"].get("sha256") == digest(cohort)
            and bool(result.get("execution_evidence")))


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
        if not is_managed_trial(row, metadata):
            raise ValueError("Only cohort-bound managed training evidence can be frozen")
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
            "version": IDENTITY_VERSION, "executable": source, "executable_sha256": row["strategy_sha256"],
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
    if identity.get("version") != IDENTITY_VERSION or identity["runtime"].get("version") != RUNTIME_VERSION:
        raise ValueError("Frozen candidate predates identity version 2; re-freeze from journaled training evidence")
    changed = runtime_differences(identity["runtime"], runtime_identity())
    if changed:
        raise ValueError("Frozen candidate executable or dependency context changed: " + ", ".join(changed[:8]))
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
