"""Workstream I: versioned, evidence-bound statistical diagnostics and governance.

Computation success, calibration status, statistical significance, economic viability
and research eligibility are separate fields. No single value authorizes anything:
external validation and live eligibility are permanently disabled in this phase.
Phase 1B diagnostic records (``backtest.diagnostic_schema``) keep their quarantined or
historical status and are not reinterpreted here.
"""

from __future__ import annotations

import json
import math
import re
from numbers import Real
from pathlib import Path

from autotrader.journal import digest
from autotrader.stats import inference
from autotrader.stats.multiplicity import search_history
from autotrader.stats.protocol import PROTOCOL, protocol_digest
from autotrader.stats.returns import ReturnSeries, StatisticalRefusal

RECORD_VERSION = 2
CALIBRATION_FILE = Path(__file__).with_name("calibration_status.json")
STATUSES = set(PROTOCOL["governance"]["statuses"])
BINDING_KEYS = ("candidate_sha256", "cohort_sha256", "dataset_sha256", "runtime_sha256", "evidence_sha256")
METHOD_FOR = {"hac": "hac_mean_t", "bootstrap": "stationary_bootstrap_mean"}


def calibration_status(method: str, n: int, *, source: Path = CALIBRATION_FILE) -> str:
    """No independent calibration approval trust root is configured."""
    return "uncalibrated_method"


def _check_probability(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Invalid p-value")


def _check_result(computation, result):
    if computation == "completed" or result.get("p_value") is not None:
        _check_probability(result.get("p_value"))
    if computation == "completed":
        n, estimate, interval = result.get("n"), result.get("estimate"), result.get("ci")
        if (type(n) is not int or n < 2 or not isinstance(estimate, Real) or not math.isfinite(estimate)
                or not isinstance(interval, (tuple, list)) or len(interval) != 2
                or any(not isinstance(value, Real) or not math.isfinite(value) for value in interval)
                or interval[0] > interval[1]):
            raise ValueError("Invalid statistical result")


def statistical_record(*, binding: dict, claim: str, result: dict, method: str, method_config: dict,
                       history: dict | None, seeds: list[int], calibration: str) -> dict:
    missing = [key for key in BINDING_KEYS if not re.fullmatch(r"[0-9a-f]{64}", str(binding.get(key)))]
    if missing:
        raise ValueError(f"Statistical diagnostics must bind to {missing}")
    computation = result.get("status", "unavailable")
    if computation not in STATUSES:
        raise ValueError("Unknown computation status")
    if method not in {*METHOD_FOR.values(), "hac_sharpe"} or claim not in set(inference.CLAIMS) - {"predictive_signal"}:
        raise ValueError("Unsupported diagnostic method or claim")
    _check_result(computation, result)
    calibration = calibration if calibration == "calibration_failure" else "uncalibrated_method"
    reason = result.get("reason") or "No independently approved calibration and family evidence"
    record = {
        "version": RECORD_VERSION, "protocol_version": PROTOCOL["version"], "protocol_sha256": protocol_digest(),
        "binding": {key: binding[key] for key in (*BINDING_KEYS, "benchmark_sha256") if key in binding},
        "research_family": history["family"]["name"] if history else None,
        "search_history_sha256": history["sha256"] if history else None,
        "claim": claim, "method": method, "method_config": method_config, "seeds": seeds,
        "computation_status": computation, "reason": reason,
        "calibration_status": calibration,
        "result": {k: v for k, v in result.items() if k not in ("status", "reason", "significant")},
        "raw_p_value": result.get("p_value"), "family_adjusted_p_value": None,
        "statistical_significance": None,
        "economic_viability": None,
        "research_eligibility": "development_evidence_only",
        "requires_independent_confirmation": True,
        "external_validation": "disabled", "live_eligibility": False,
    }
    record["sha256"] = digest({k: v for k, v in record.items() if k != "sha256"})
    return record


def verify_statistical_record(record: dict) -> None:
    """Structural and governance invariants; refuses any record that could confer authority."""
    if record.get("version") != RECORD_VERSION or record.get("protocol_version") != PROTOCOL["version"]:
        raise ValueError("Unknown statistical record or protocol version")
    if record["sha256"] != digest({k: v for k, v in record.items() if k != "sha256"}):
        raise ValueError("Statistical record digest mismatch")
    if record["computation_status"] not in STATUSES:
        raise ValueError("Unknown computation status")
    if record["live_eligibility"] is not False or record["external_validation"] != "disabled" \
            or record["research_eligibility"] != "development_evidence_only":
        raise ValueError("Statistical diagnostics cannot confer validation or live authority")
    if record.get("protocol_sha256") != protocol_digest():
        raise ValueError("Protocol digest mismatch")
    _check_result(record["computation_status"], record["result"])
    if record["result"].get("p_value") != record.get("raw_p_value"):
        raise ValueError("Raw p-value disagrees with result")
    if (record.get("calibration_status") not in {"uncalibrated_method", "calibration_failure"}
            or record.get("requires_independent_confirmation") is not True
            or any(record.get(field) is not None for field in
                   ("statistical_significance", "family_adjusted_p_value", "economic_viability"))):
        raise ValueError("Uncalibrated diagnostics cannot confer authority")
    if any(not re.fullmatch(r"[0-9a-f]{64}", str(record["binding"].get(key))) for key in BINDING_KEYS):
        raise ValueError("Incomplete evidence binding")


def diagnose_training_trial(registry, trial_id: int, claim: str, *, method: str = "hac", benchmark=None,
                            delta_annual: float | None = None, calibration_source: Path = CALIBRATION_FILE) -> dict:
    """Build a diagnostic from a single verified training snapshot."""
    with registry.journal.read_snapshot():
        return _diagnose_locked(registry, trial_id, claim, method, benchmark, delta_annual)


def _diagnose_locked(registry, trial_id, claim, method, benchmark, delta_annual):
    from autotrader.candidate_identity import is_managed_trial
    from autotrader.execution_evidence import read

    found = registry._conn.execute(
        """SELECT t.result_json, t.experiment_id, e.partition FROM research_trials t
           JOIN research_experiments e ON e.id = t.experiment_id WHERE t.id = ? AND t.ok = 1""",
        (trial_id,),
    ).fetchone()
    if found is None:
        raise StatisticalRefusal("unavailable", "Unknown or unsuccessful research trial")
    _, checkpoint = registry.journal.verify_projections_locked(evidence_partition="train")
    result_row, experiment_id, partition = json.loads(found[0]), found[1], found[2]
    metadata = registry.journal.experiment_metadata_locked(experiment_id)  # journal-verified metadata
    if partition != "train" or not is_managed_trial(result_row, metadata):
        raise StatisticalRefusal("unavailable", "Only managed training evidence may be diagnosed in Phase 1C")
    ref = result_row["execution_evidence"]
    series = ReturnSeries.from_evidence(read(registry.evidence_root, ref))
    if benchmark is not None:
        from autotrader.stats.benchmarks import aligned_benchmark_returns
        benchmark = aligned_benchmark_returns(series, benchmark)
    family = (metadata.get("research_family") or {}).get("name")
    history = search_history(registry, family, _verified_snapshot=True) if family else None
    result = inference.evaluate_claim(claim, returns=series.returns, periods_per_year=series.periods_per_year,
                                      benchmark=benchmark, delta_annual=delta_annual, method=method)
    test_method = "hac_sharpe" if claim == "risk_adjusted" else METHOD_FOR[method]
    binding = {"candidate_sha256": digest({"trial_id": trial_id, "result": result_row, "journal": checkpoint}),
               "cohort_sha256": digest(metadata["scored_cohort"]),
               "dataset_sha256": digest(metadata.get("dataset") or metadata.get("data_snapshot")),
               "runtime_sha256": digest(metadata.get("execution_runtime") or metadata.get("runtime")),
               "evidence_sha256": ref["sha256"],
               "benchmark_sha256": digest(benchmark.tolist()) if benchmark is not None else None}
    seeds = [result["seed"]] if "seed" in result else []
    return statistical_record(
        binding=binding, claim=claim, result=result, method=test_method,
        method_config=PROTOCOL["methods"].get(test_method, {}), history=history, seeds=seeds,
        calibration=calibration_status(test_method, len(series.returns), source=CALIBRATION_FILE))
