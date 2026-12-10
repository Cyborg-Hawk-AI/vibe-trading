"""Workstream I: versioned, evidence-bound statistical diagnostics and governance.

Computation success, calibration status, statistical significance, economic viability
and research eligibility are separate fields. No single value authorizes anything:
external validation and live eligibility are permanently disabled in this phase.
Phase 1B diagnostic records (``backtest.diagnostic_schema``) keep their quarantined or
historical status and are not reinterpreted here.
"""

from __future__ import annotations

import json
from pathlib import Path

from autotrader.journal import digest
from autotrader.stats import inference
from autotrader.stats.multiplicity import search_history
from autotrader.stats.protocol import PROTOCOL, protocol_digest
from autotrader.stats.returns import ReturnSeries, StatisticalRefusal

RECORD_VERSION = 1
CALIBRATION_FILE = Path(__file__).with_name("calibration_status.json")
STATUSES = set(PROTOCOL["governance"]["statuses"])
BINDING_KEYS = ("candidate_sha256", "cohort_sha256", "dataset_sha256", "runtime_sha256", "evidence_sha256")
METHOD_FOR = {"hac": "hac_mean_t", "bootstrap": "stationary_bootstrap_mean", "sharpe": "hac_sharpe"}


def calibration_status(method: str, n: int, *, source: Path = CALIBRATION_FILE) -> str:
    """'calibrated' only when every required case passed at the largest calibrated n <= the sample size."""
    if not source.exists():
        return "uncalibrated_method"
    status = json.loads(source.read_text())
    if status.get("protocol_sha256") != protocol_digest():
        return "uncalibrated_method"  # calibration evidence belongs to a different protocol version
    passing = status.get("passing_sample_sizes", {}).get(method)
    if passing is None:
        return "uncalibrated_method"
    eligible = [size for size in PROTOCOL["calibration"]["sample_sizes"] if size <= n]
    if not eligible or max(eligible) not in passing:
        return "calibration_failure"
    return "calibrated"


def statistical_record(*, binding: dict, claim: str, result: dict, method: str, method_config: dict,
                       history: dict | None, seeds: list[int], calibration: str) -> dict:
    missing = [key for key in BINDING_KEYS if not binding.get(key)]
    if missing:
        raise ValueError(f"Statistical diagnostics must bind to {missing}")
    computation = result.get("status", "unavailable")
    significant = None
    family_adjusted_p = None
    reason = result.get("reason")
    if computation == "completed":
        if calibration != "calibrated":
            reason = f"method not calibrated for n={result.get('n')}"
        elif history is None:
            reason = "no predeclared research family; inferential claim unavailable"
        elif history["budget_exhausted"]:
            reason = "research family search budget exhausted"
        else:
            # Conservative fixed-family reference over the cumulative (never reset) search history.
            # Protocol 1C.2: adjust over the predeclared budget, never only the hypotheses tried so far.
            family_size = max(1, history["family"]["search_budget"], history["unique_hypotheses"])
            family_adjusted_p = min(1.0, result["p_value"] * family_size)
            significant = family_adjusted_p <= PROTOCOL["thresholds"]["family_alpha"]
    record = {
        "version": RECORD_VERSION, "protocol_version": PROTOCOL["version"], "protocol_sha256": protocol_digest(),
        "binding": {key: binding[key] for key in BINDING_KEYS},
        "research_family": history["family"]["name"] if history else None,
        "search_history_sha256": history["sha256"] if history else None,
        "claim": claim, "method": method, "method_config": method_config, "seeds": seeds,
        "computation_status": computation, "reason": reason,
        "calibration_status": calibration,
        "result": {k: v for k, v in result.items() if k not in ("status", "reason", "significant")},
        "raw_p_value": result.get("p_value"), "family_adjusted_p_value": family_adjusted_p,
        "statistical_significance": significant,
        "economic_viability": (significant if claim == "economic_viability" else None),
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
    if record["statistical_significance"] is not None and (
            record["computation_status"] != "completed" or record["calibration_status"] != "calibrated"
            or record["research_family"] is None or record["family_adjusted_p_value"] is None):
        raise ValueError("Significance requires completed, calibrated, family-accounted inference")
    if any(not record["binding"].get(key) for key in BINDING_KEYS):
        raise ValueError("Incomplete evidence binding")


def diagnose_training_trial(registry, trial_id: int, claim: str, *, method: str = "hac", benchmark=None,
                            delta_annual: float | None = None, calibration_source: Path = CALIBRATION_FILE) -> dict:
    """Build a statistical diagnostic from a managed training trial's retained evidence only."""
    from autotrader.candidate_identity import is_managed_trial
    from autotrader.execution_evidence import read

    found = registry._conn.execute(
        """SELECT t.result_json, t.experiment_id, e.partition FROM research_trials t
           JOIN research_experiments e ON e.id = t.experiment_id WHERE t.id = ? AND t.ok = 1""",
        (trial_id,),
    ).fetchone()
    if found is None:
        raise StatisticalRefusal("unavailable", "Unknown or unsuccessful research trial")
    result_row, experiment_id, partition = json.loads(found[0]), found[1], found[2]
    metadata = registry.journal.experiment_metadata_locked(experiment_id)  # journal-verified metadata
    if partition != "train" or not is_managed_trial(result_row, metadata):
        raise StatisticalRefusal("unavailable", "Only managed training evidence may be diagnosed in Phase 1C")
    ref = result_row["execution_evidence"]
    series = ReturnSeries.from_evidence(read(registry.evidence_root, ref))
    family = (metadata.get("research_family") or {}).get("name")
    history = search_history(registry, family) if family else None
    result = inference.evaluate_claim(claim, returns=series.returns, periods_per_year=series.periods_per_year,
                                      benchmark=benchmark, delta_annual=delta_annual, method=method)
    test_method = "hac_sharpe" if claim == "risk_adjusted" else METHOD_FOR[method]
    binding = {"candidate_sha256": digest(result_row.get("genome")),
               "cohort_sha256": digest(metadata["scored_cohort"]),
               "dataset_sha256": digest(metadata.get("dataset") or metadata.get("data_snapshot")),
               "runtime_sha256": digest(metadata.get("execution_runtime") or metadata.get("runtime")),
               "evidence_sha256": ref["sha256"]}
    seeds = [result["seed"]] if "seed" in result else []
    return statistical_record(
        binding=binding, claim=claim, result=result, method=test_method,
        method_config=PROTOCOL["methods"].get(test_method, {}), history=history, seeds=seeds,
        calibration=calibration_status(test_method, len(series.returns), source=calibration_source))
