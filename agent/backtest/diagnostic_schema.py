"""Versioned research diagnostics. No diagnostic confers significance, validation, promotion or live authority."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
import math
from numbers import Integral, Real
import re

#: Version 2 corrects the accounting kernels and quarantines invalid inference.
#: Version 1 records remain verifiable as historical artifacts with invalid status.
VERSION = 2
SUPPORTED_VERSIONS = {1, 2}
QUARANTINE = {
    "monte_carlo": ("Quarantined: trade-PnL permutation is not a valid null for strategy significance "
                    "and per-trade returns have no fixed period to annualize"),
    "bootstrap": ("Quarantined: IID resampling of dependent returns gives uncalibrated intervals"),
}
#: Status of retained version 1 records. None confers significance, validation or promotion.
HISTORICAL_STATUS = {
    "monte_carlo": "invalid_trade_permutation_null_and_annualization",
    "bootstrap": "invalid_iid_bootstrap_of_dependent_returns",
    "walk_forward": "superseded_defective_boundary_and_initial_capital_accounting",
}
METHOD_CONFIG = {
    "monte_carlo": {"n_simulations": 1000, "seed": 42},
    "bootstrap": {"n_bootstrap": 1000, "confidence": .95, "seed": 42},
    "walk_forward": {"n_windows": 5},
}
IDENTITY_KEYS = {"candidate_sha256", "attempt_id", "cohort_sha256", "evidence_sha256", "runtime_sha256"}
STATUSES = {"completed", "failed", "incomplete", "unavailable", "inapplicable", "quarantined"}
MC_KEYS = {
    "actual_sharpe", "p_value_sharpe", "actual_max_dd", "p_value_max_dd", "simulated_sharpe_mean",
    "simulated_sharpe_std", "simulated_sharpe_p5", "simulated_sharpe_p95", "n_simulations", "n_trades",
}
BOOT_KEYS = {
    "observed_sharpe", "ci_lower", "ci_upper", "median_sharpe", "prob_positive", "confidence", "n_bootstrap",
}
WF_KEYS = {
    "n_windows", "windows", "profitable_windows", "consistency_rate",
    "return_mean", "return_std", "sharpe_mean", "sharpe_std",
}
WINDOW_KEYS = {"window", "start", "end", "return", "sharpe", "max_dd", "trades", "win_rate"}
WF_KEYS_V2 = WF_KEYS | {"segmentation", "total_return", "compounded_return", "return_basis"}


def canonical_digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def _keys(value, expected):
    if not isinstance(value, dict) or value.keys() != expected:
        raise ValueError("Missing or irrelevant diagnostic fields")


def _real(value, lower=-math.inf, upper=math.inf):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or not lower <= value <= upper:
        raise ValueError("Invalid diagnostic numeric domain")


def _count(value, minimum=0):
    if isinstance(value, bool) or not isinstance(value, Integral) or value < minimum:
        raise ValueError("Invalid diagnostic sample count")


def _hex(value, length=64):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{" + str(length) + "}", value) is not None


def verify_identity(identity):
    _keys(identity, IDENTITY_KEYS)
    if not all(_hex(value, 32 if key == "attempt_id" else 64) for key, value in identity.items()):
        raise ValueError("Malformed diagnostic binding")


def method_config(method, supplied):
    if method not in METHOD_CONFIG or not isinstance(supplied, dict) or supplied.keys() - METHOD_CONFIG[method].keys():
        raise ValueError("Invalid diagnostic method configuration")
    result = dict(METHOD_CONFIG[method], **supplied)
    for key, value in result.items():
        if key == "confidence":
            _real(value)
            if not 0 < value < 1:
                raise ValueError("Confidence must be strictly between zero and one")
        else:
            _count(value, 0 if key == "seed" else 1)
    return result


def _discrete_probability(value, n):
    _real(value, 0., 1.)
    if not math.isclose(value, round(value * n) / n, abs_tol=.000050001):
        raise ValueError("Probability contradicts diagnostic sample count")


def validate_metrics(method, metrics, config, sample_count):
    _count(sample_count)
    if method == "monte_carlo":
        _keys(metrics, MC_KEYS)
        _count(sample_count, 3)
        for field in ("actual_sharpe", "simulated_sharpe_mean", "simulated_sharpe_p5", "simulated_sharpe_p95"):
            _real(metrics[field])
        _real(metrics["simulated_sharpe_std"], 0.)
        _real(metrics["actual_max_dd"], -1., 0.)
        _count(metrics["n_simulations"], 1)
        _count(metrics["n_trades"], 3)
        if (metrics["simulated_sharpe_p5"] > metrics["simulated_sharpe_p95"]
                or metrics["n_trades"] != sample_count
                or metrics["n_simulations"] != config["n_simulations"]):
            raise ValueError("Contradictory permutation output")
        for field in ("p_value_sharpe", "p_value_max_dd"):
            _discrete_probability(metrics[field], config["n_simulations"])
    elif method == "bootstrap":
        _keys(metrics, BOOT_KEYS)
        _count(sample_count, 5)
        for field in ("observed_sharpe", "ci_lower", "ci_upper", "median_sharpe", "confidence"):
            _real(metrics[field])
        _count(metrics["n_bootstrap"], 1)
        if (not metrics["ci_lower"] <= metrics["median_sharpe"] <= metrics["ci_upper"]
                or metrics["confidence"] != config["confidence"]
                or metrics["n_bootstrap"] != config["n_bootstrap"]):
            raise ValueError("Contradictory bootstrap output")
        _discrete_probability(metrics["prob_positive"], config["n_bootstrap"])
    elif method == "walk_forward":
        _keys(metrics, WF_KEYS)
        n = config["n_windows"]
        _count(sample_count, 3 * n)
        _count(metrics["n_windows"], 1)
        _count(metrics["profitable_windows"])
        windows = metrics["windows"]
        if not isinstance(windows, list) or len(windows) != n or metrics["n_windows"] != n:
            raise ValueError("Walk-forward window count mismatch")
        last_end = None
        for position, window in enumerate(windows, 1):
            _keys(window, WINDOW_KEYS)
            _count(window["window"], 1)
            start, end = (date.fromisoformat(window[field]) for field in ("start", "end"))
            if window["window"] != position or start > end or (last_end and start < last_end):
                raise ValueError("Invalid walk-forward ordering")
            last_end = end
            _real(window["return"], -1.)
            _real(window["sharpe"])
            _real(window["max_dd"], -1., 0.)
            _count(window["trades"])
            if window["trades"]:
                _discrete_probability(window["win_rate"], window["trades"])
            else:
                _real(window["win_rate"], 0., 0.)
        wins = sum(window["return"] > 0 for window in windows)
        _real(metrics["consistency_rate"], 0., 1.)
        if metrics["profitable_windows"] != wins or metrics["consistency_rate"] != round(wins / n, 4):
            raise ValueError("Contradictory walk-forward consistency")
        for stem, precision in (("return", 6), ("sharpe", 4)):
            values = [window[stem] for window in windows]
            mean = sum(values) / n
            deviation = math.sqrt(sum((value - mean) ** 2 for value in values) / n)
            _real(metrics[f"{stem}_mean"])
            _real(metrics[f"{stem}_std"], 0.)
            if not all(math.isclose(actual, expected, abs_tol=10 ** -precision)
                       for actual, expected in ((metrics[f"{stem}_mean"], mean), (metrics[f"{stem}_std"], deviation))):
                raise ValueError("Walk-forward summary contradicts windows")
    else:
        raise ValueError("Unsupported diagnostic method")


def _validate_segments_v2(metrics, config, sample_count):
    """Version 2 sequential segments: exact compounding reconciliation, no rounding of returns."""
    _keys(metrics, WF_KEYS_V2)
    n = config["n_windows"]
    _count(sample_count, 3 * n)
    if (metrics["segmentation"] != "fixed_replay_segments_no_retraining"
            or metrics["return_basis"] not in {"initial_capital", "first_mark"}):
        raise ValueError("Segments must describe one fixed replay")
    windows = metrics["windows"]
    if not isinstance(windows, list) or len(windows) != n or metrics["n_windows"] != n:
        raise ValueError("Walk-forward window count mismatch")
    last_end = None
    for position, window in enumerate(windows, 1):
        _keys(window, WINDOW_KEYS)
        start, end = (date.fromisoformat(window[field]) for field in ("start", "end"))
        if window["window"] != position or start > end or (last_end and start < last_end):
            raise ValueError("Invalid walk-forward ordering")
        last_end = end
        _real(window["return"], -1.)
        _real(window["sharpe"])
        _real(window["max_dd"], -1., 0.)
        _count(window["trades"])
        if window["trades"]:
            _discrete_probability(window["win_rate"], window["trades"])
        else:
            _real(window["win_rate"], 0., 0.)
    returns = [window["return"] for window in windows]
    compounded = math.prod(1 + value for value in returns) - 1
    _real(metrics["total_return"], -1.)
    _real(metrics["compounded_return"], -1.)
    if not (math.isclose(metrics["compounded_return"], compounded, rel_tol=1e-9, abs_tol=1e-12)
            and math.isclose(metrics["total_return"], compounded, rel_tol=1e-9, abs_tol=1e-12)):
        raise ValueError("Segment returns do not reconcile to the replay return")
    wins = sum(value > 0 for value in returns)
    mean = sum(returns) / n
    deviation = math.sqrt(sum((value - mean) ** 2 for value in returns) / n)
    if (metrics["profitable_windows"] != wins or metrics["consistency_rate"] != round(wins / n, 4)
            or not math.isclose(metrics["return_mean"], mean, rel_tol=1e-9, abs_tol=1e-12)
            or not math.isclose(metrics["return_std"], deviation, rel_tol=1e-9, abs_tol=1e-12)):
        raise ValueError("Walk-forward summary contradicts windows")
    sharpes = [window["sharpe"] for window in windows]
    sharpe_mean = sum(sharpes) / n
    if not math.isclose(metrics["sharpe_mean"], sharpe_mean, abs_tol=1e-4):
        raise ValueError("Walk-forward summary contradicts windows")


def historical_status(record) -> str:
    """Interpretation of a retained diagnostic record. Nothing here confers authority."""
    if record.get("version") == 1:
        return HISTORICAL_STATUS.get(record.get("method"), "unsupported")
    if record.get("method") in QUARANTINE:
        return "invalid_quarantined"
    return "descriptive_only"


def verify_record(record, method, *, identity=None, series_sha256=None, require_complete=True):
    fields = {"version", "method", "status", "identity", "series_sha256", "config", "sample_count",
              "annualization", "inference", "metrics", "error"}
    _keys(record, fields)
    version = record["version"]
    if type(version) is not int or version not in SUPPORTED_VERSIONS or record["method"] != method:
        raise ValueError("Invalid diagnostic completion record")
    if version == 1:
        if record["status"] not in STATUSES - {"quarantined"} or record["inference"] != "diagnostic_only":
            raise ValueError("Invalid diagnostic completion record")
    else:
        quarantined = method in QUARANTINE
        if (record["status"] not in STATUSES or record["inference"] != (
                "invalid_quarantined" if quarantined else "descriptive_only")
                or (record["status"] == "quarantined") != quarantined):
            raise ValueError("Invalid diagnostic completion record")
        if quarantined:
            if record["metrics"] is not None or record["error"] != QUARANTINE[method] or require_complete:
                raise ValueError("Quarantined diagnostic cannot complete")
            return
    if identity is not None:
        verify_identity(identity)
        if record["identity"] != identity:
            raise ValueError("Diagnostic identity mismatch")
    if record["identity"] is not None:
        verify_identity(record["identity"])
    if series_sha256 is not None and record["series_sha256"] != series_sha256:
        raise ValueError("Diagnostic return series identity mismatch")
    if record["status"] != "completed":
        if require_complete or record["metrics"] is not None or not isinstance(record["error"], str) or not record["error"]:
            raise ValueError("Diagnostic did not complete")
        return
    if record["error"] is not None or not _hex(record["series_sha256"]):
        raise ValueError("Completed diagnostic lacks valid evidence")
    effective = method_config(method, record["config"])
    if effective != record["config"]:
        raise ValueError("Diagnostic configuration incomplete")
    _real(record["annualization"], 1.)
    if version == 1:
        if method == "monte_carlo" and record["annualization"] != 252:
            raise ValueError("Permutation kernel uses fixed annualization")
        validate_metrics(method, record["metrics"], effective, record["sample_count"])
    elif method == "walk_forward":
        _validate_segments_v2(record["metrics"], effective, record["sample_count"])
    else:
        raise ValueError("Unsupported diagnostic method")
