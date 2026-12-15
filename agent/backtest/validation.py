"""Descriptive diagnostics for backtest results.

Statistical status (diagnostic schema version 2):
  - Trade-PnL permutation ("monte_carlo"): QUARANTINED. Reordering one set of
    trade PnLs is not a valid null for strategy significance, and per-trade
    returns have no fixed period to annualize. It establishes nothing.
  - IID bootstrap of returns ("bootstrap"): QUARANTINED. Resampling dependent
    returns independently yields uncalibrated intervals.
  - Sequential segments ("walk_forward"): descriptive only. The segments
    partition ONE fixed replay; no model is retrained between segments, so
    this is not walk-forward validation. Segment returns compound exactly to
    the replay's total return from initial capital.

No output of this module establishes statistical significance, validation
success, promotion or live eligibility. Phase 1C owns calibrated inference.

Usage: called by BaseEngine.run_backtest when config["validation"] is present,
or invoked directly on backtest outputs.
"""

from __future__ import annotations

import json
import math
from numbers import Integral, Real
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd

from backtest.models import TradeRecord
from backtest.diagnostic_schema import (
    METHOD_CONFIG, QUARANTINE, VERSION, canonical_digest, method_config, verify_identity, verify_record,
)


# ─── Monte Carlo Permutation Test ───


def monte_carlo_test(
    trades: List[TradeRecord],
    initial_capital: float,
    n_simulations: int = 1000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Shuffle trade PnL order to test path significance.

    Null hypothesis: the observed Sharpe / max-drawdown is no better than
    a random ordering of the same trades.

    Args:
        trades: Completed round-trip trades from backtest.
        initial_capital: Starting capital.
        n_simulations: Number of random permutations.
        seed: Random seed for reproducibility.

    Returns:
        Dict with actual_sharpe, p_value_sharpe, actual_max_dd,
        p_value_max_dd, simulated_sharpes (percentiles).
    """
    if isinstance(n_simulations, bool) or not isinstance(n_simulations, Integral) or n_simulations < 1:
        return {
            "error": f"n_simulations must be >= 1, got {n_simulations}",
            "p_value_sharpe": 1.0,
        }
    if isinstance(seed, bool) or not isinstance(seed, Integral) or seed < 0:
        return {"error": f"seed must be >= 0, got {seed}", "p_value_sharpe": 1.0}
    if len(trades) < 3:
        return {"error": "need at least 3 trades", "p_value_sharpe": 1.0}

    pnls = np.array([t.pnl for t in trades])
    actual = _path_metrics(pnls, initial_capital)

    rng = np.random.default_rng(seed)
    sharpe_count = 0
    dd_count = 0
    sim_sharpes = []

    for _ in range(n_simulations):
        shuffled = rng.permutation(pnls)
        sim = _path_metrics(shuffled, initial_capital)
        sim_sharpes.append(sim["sharpe"])
        if sim["sharpe"] >= actual["sharpe"]:
            sharpe_count += 1
        if sim["max_dd"] >= actual["max_dd"]:  # less negative = "better"
            dd_count += 1

    sim_arr = np.array(sim_sharpes)
    return {
        "actual_sharpe": round(actual["sharpe"], 4),
        "actual_max_dd": round(actual["max_dd"], 4),
        "p_value_sharpe": round(sharpe_count / n_simulations, 4),
        "p_value_max_dd": round(dd_count / n_simulations, 4),
        "simulated_sharpe_mean": round(float(sim_arr.mean()), 4),
        "simulated_sharpe_std": round(float(sim_arr.std()), 4),
        "simulated_sharpe_p5": round(float(np.percentile(sim_arr, 5)), 4),
        "simulated_sharpe_p95": round(float(np.percentile(sim_arr, 95)), 4),
        "n_simulations": n_simulations,
        "n_trades": len(trades),
        "inference": QUARANTINE["monte_carlo"],
    }


def _path_metrics(pnls: np.ndarray, initial_capital: float) -> Dict[str, float]:
    """Per-trade return ratio and maximum drawdown of a PnL path from initial capital.

    Initial capital is the first mark, so a first losing trade is a drawdown
    (capital 100, PnL [-10, 0, 0] -> 10%). Every trade's return, including the
    first, is measured against the equity before it. Trades have no fixed
    period, so the ratio is NOT annualized.
    """
    equity = np.r_[initial_capital, initial_capital + np.cumsum(pnls)]
    returns = np.diff(equity) / equity[:-1]
    std = returns.std()
    sharpe = float(returns.mean() / (std + 1e-10))
    peak = np.maximum.accumulate(equity)
    dd = (equity - peak) / np.where(peak > 0, peak, 1.0)
    max_dd = float(dd.min())
    return {"sharpe": sharpe, "max_dd": max_dd}


def conventional_returns(equity_curve: pd.Series, initial_capital: float | None = None) -> np.ndarray:
    """Simple returns between consecutive marks, starting from initial capital when supplied.

    Initial equity 100 followed by marks [90, 91, ...] yields a first return of -10%.
    """
    values = equity_curve.to_numpy(dtype=float)
    if initial_capital is not None:
        values = np.r_[float(initial_capital), values]
    return values[1:] / values[:-1] - 1.0


# ─── Bootstrap Sharpe CI ───


def bootstrap_sharpe_ci(
    equity_curve: pd.Series,
    n_bootstrap: int = 1000,
    confidence: float = 0.95,
    bars_per_year: int = 252,
    seed: int = 42,
    initial_capital: float | None = None,
) -> Dict[str, Any]:
    """Resample daily returns to estimate Sharpe confidence interval.

    Args:
        equity_curve: Equity time series.
        n_bootstrap: Number of bootstrap samples.
        confidence: Confidence level (e.g. 0.95 for 95% CI).
        bars_per_year: Annualisation factor.
        seed: Random seed.

    Returns:
        Dict with observed_sharpe, ci_lower, ci_upper, median_sharpe,
        prob_positive (fraction of samples with Sharpe > 0).
    """
    if isinstance(n_bootstrap, bool) or not isinstance(n_bootstrap, Integral) or n_bootstrap < 1:
        return {"error": f"n_bootstrap must be >= 1, got {n_bootstrap}"}
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, Real)
        or not math.isfinite(float(confidence))
        or not 0.0 < confidence < 1.0
    ):
        return {"error": f"confidence must be in (0, 1), got {confidence}"}
    if isinstance(seed, bool) or not isinstance(seed, Integral) or seed < 0:
        return {"error": f"seed must be >= 0, got {seed}"}

    returns = conventional_returns(equity_curve, initial_capital)
    returns = returns[np.isfinite(returns)]
    if len(returns) < 5:
        return {"error": "need at least 5 return observations"}

    observed = _sharpe(returns, bars_per_year)

    rng = np.random.default_rng(seed)
    boot_sharpes = []
    for _ in range(n_bootstrap):
        sample = rng.choice(returns, size=len(returns), replace=True)
        boot_sharpes.append(_sharpe(sample, bars_per_year))

    arr = np.array(boot_sharpes)
    alpha = (1 - confidence) / 2
    lower = float(np.percentile(arr, alpha * 100))
    upper = float(np.percentile(arr, (1 - alpha) * 100))
    prob_pos = float(np.mean(arr > 0))

    return {
        "observed_sharpe": round(observed, 4),
        "ci_lower": round(lower, 4),
        "ci_upper": round(upper, 4),
        "median_sharpe": round(float(np.median(arr)), 4),
        "prob_positive": round(prob_pos, 4),
        "confidence": confidence,
        "n_bootstrap": n_bootstrap,
        "inference": QUARANTINE["bootstrap"],
    }


def _sharpe(returns: np.ndarray, bars_per_year: int = 252) -> float:
    std = returns.std()
    return float(returns.mean() / (std + 1e-10) * np.sqrt(bars_per_year))


# ─── Walk-Forward Analysis ───


def walk_forward_analysis(
    equity_curve: pd.Series,
    trades: List[TradeRecord],
    n_windows: int = 5,
    bars_per_year: int = 252,
    initial_capital: float | None = None,
) -> Dict[str, Any]:
    """Partition one fixed replay into sequential segments (no retraining).

    Every conventional return belongs to exactly one segment, including the
    return across each segment boundary and, when ``initial_capital`` is
    supplied, the first return from initial capital. Each segment's return is
    measured from the mark preceding it, so segment returns compound exactly
    to the replay's total return.

    Returns:
        Per-segment returns, drawdowns and descriptive consistency counts.
    """
    if isinstance(n_windows, bool) or not isinstance(n_windows, Integral) or n_windows < 1:
        return {"error": f"n_windows must be >= 1, got {n_windows}"}
    if len(equity_curve) < n_windows * 2:
        return {"error": f"need at least {n_windows * 2} bars for {n_windows} windows"}

    dates = equity_curve.index
    indices = dates
    marks = equity_curve.to_numpy(dtype=float)
    if initial_capital is not None:
        bases = np.r_[float(initial_capital), marks[:-1]]
        first_offset = 0
    else:
        bases = marks[:-1]
        marks, indices = marks[1:], indices[1:]
        first_offset = 1
    returns = marks / bases - 1.0
    size = len(returns) // n_windows
    windows = []
    for i in range(n_windows):
        lo = i * size
        hi = (i + 1) * size if i < n_windows - 1 else len(returns)
        base = float(bases[lo])
        path = np.r_[base, marks[lo:hi]]
        # A segment spans from the mark preceding its first return to its last mark,
        # so adjacent segments share one boundary date and no return is dropped.
        win_start, win_end = dates[max(lo + first_offset - 1, 0)], indices[hi - 1]
        win_returns = returns[lo:hi]
        ret = float(path[-1] / base - 1)
        sharpe = _sharpe(win_returns, bars_per_year) if len(win_returns) > 1 else 0.0
        peak = np.maximum.accumulate(path)
        max_dd = float(((path - peak) / np.where(peak > 0, peak, 1.0)).min())
        win_trades = [t for t in trades
                      if (win_start <= t.entry_time if i == 0 else win_start < t.entry_time) and t.entry_time <= win_end]
        win_pnls = [t.pnl for t in win_trades]
        win_rate = len([p for p in win_pnls if p > 0]) / len(win_pnls) if win_pnls else 0.0
        windows.append(
            {
                "window": i + 1,
                "start": str(win_start.date()) if hasattr(win_start, "date") else str(win_start),
                "end": str(win_end.date()) if hasattr(win_end, "date") else str(win_end),
                "return": ret,
                "sharpe": round(sharpe, 4),
                "max_dd": round(max_dd, 6),
                "trades": len(win_trades),
                "win_rate": round(win_rate, 4),
            }
        )

    returns_list = [w["return"] for w in windows]
    sharpes_list = [w["sharpe"] for w in windows]
    profitable_windows = sum(1 for r in returns_list if r > 0)
    total = float(marks[-1] / bases[0] - 1)
    compounded = float(np.prod([1 + r for r in returns_list]) - 1)
    return {
        "segmentation": "fixed_replay_segments_no_retraining",
        "n_windows": n_windows,
        "windows": windows,
        "profitable_windows": profitable_windows,
        "consistency_rate": round(profitable_windows / n_windows, 4),
        "return_mean": float(np.mean(returns_list)),
        "return_std": float(np.std(returns_list)),
        "sharpe_mean": round(float(np.mean(sharpes_list)), 4),
        "sharpe_std": round(float(np.std(sharpes_list)), 4),
        "total_return": total,
        "compounded_return": compounded,
        "return_basis": "initial_capital" if first_offset == 0 else "first_mark",
    }


# ─── Runner integration ───


def _sample_context(equity, trades, initial):
    if not isinstance(equity.index, pd.DatetimeIndex) or equity.index.hasnans:
        raise ValueError("Diagnostics require a timestamped observation series")
    if not equity.index.is_monotonic_increasing or not equity.index.is_unique:
        raise ValueError("Diagnostics require ordered unique observations")
    values = equity.to_numpy(dtype=float)
    if not math.isfinite(initial) or initial <= 0 or not np.isfinite(values).all():
        raise ValueError("Nonfinite equity or invalid initial capital")
    realized = [(str(t.symbol), str(t.entry_time), str(t.exit_time), float(t.pnl)) for t in trades]
    return canonical_digest({
        "initial_capital": initial, "equity": [[ts.isoformat(), float(v)] for ts, v in zip(equity.index, values)],
        "trades": realized,
    })


def _diagnostic_input_error(method, equity, trades, initial, options):
    if method == "monte_carlo":
        pnls = [float(trade.pnl) for trade in trades]
        if len(pnls) < 3:
            return "Need at least three realized trades"
        if len(set(pnls)) < 2 or initial + sum(p for p in pnls if p < 0) <= 0:
            return "Constant or potentially insolvent permutation path"
        return None
    if (equity <= 0).any():
        return "Conventional return denominator becomes nonpositive"
    returns = conventional_returns(equity, initial)
    chunks = [returns]
    if method == "walk_forward":
        n = options["n_windows"]
        if len(equity) < 3 * n:
            return "Need at least three observed equity marks per window"
        size = len(returns) // n
        chunks = [returns[i * size:(i + 1) * size if i + 1 < n else len(returns)] for i in range(n)]
    elif len(returns) < 5:
        return "Need at least five observed returns"
    if any(np.std(chunk) <= 1e-12 for chunk in chunks):
        return "Sharpe unavailable for constant returns"
    return None


def run_validation(config, equity_curve, trades, initial_capital, bars_per_year=252, *, identity=None):
    """Produce versioned records for requested methods, including failed computations."""
    requested = config.get("validation", {})
    if not isinstance(requested, dict):
        raise ValueError("Diagnostic methods must be a mapping")
    if identity is not None:
        verify_identity(identity)
    sample_id = None
    try:
        sample_id = _sample_context(equity_curve, trades, initial_capital)
    except (TypeError, ValueError, OverflowError):
        pass
    results = {}
    for method, overrides in requested.items():
        record = {
            "version": VERSION, "method": method, "status": "failed", "identity": identity,
            "series_sha256": sample_id, "config": None, "sample_count": None,
            "annualization": None, "inference": "descriptive_only", "metrics": None, "error": None,
        }
        results[method] = record
        if method not in METHOD_CONFIG:
            record.update(status="inapplicable", error="Unsupported diagnostic method")
            continue
        try:
            options = method_config(method, overrides)
            if method in QUARANTINE:
                # Statistically invalid methods are recorded, never computed or relied upon.
                record.update(config=options, status="quarantined", inference="invalid_quarantined",
                              error=QUARANTINE[method])
                continue
            annualization = bars_per_year
            if isinstance(annualization, bool) or not isinstance(annualization, Real) or not math.isfinite(annualization) or annualization < 1:
                raise ValueError("Invalid annualization")
            record.update(config=options, sample_count=len(equity_curve), annualization=annualization)
            if sample_id is None:
                raise ValueError("Invalid or nonfinite diagnostic observations")
            unavailable = _diagnostic_input_error(method, equity_curve, trades, initial_capital, options)
            if unavailable:
                record.update(status="unavailable", error=unavailable)
                continue
            metrics = walk_forward_analysis(equity_curve, trades, bars_per_year=annualization,
                                            initial_capital=initial_capital, **options)
        except Exception as exc:
            record["error"] = type(exc).__name__ + ": diagnostic computation or input failed"
            continue
        try:
            verify_record(dict(record, status="completed", metrics=metrics), method)
        except (ValueError, TypeError, KeyError, OverflowError):
            record.update(status="incomplete", error="Kernel output did not satisfy the method schema")
        else:
            record.update(status="completed", metrics=metrics)
    return results


def verify_diagnostic_run(records, config, equity, trades, capital, annualization, identity):
    """Replay precise inputs to detect fabricated completion and substituted metrics."""
    verify_identity(identity)
    expected = run_validation(config, equity, trades, capital, annualization, identity=identity)
    if canonical_digest(records) != canonical_digest(expected):
        raise ValueError("Diagnostic run does not match independently reconstructed evidence")
    return {method: record["status"] for method, record in expected.items()}


# ─── Standalone CLI ───


def _load_equity(run_dir: Path) -> pd.Series:
    """Load equity curve from artifacts/equity.csv."""
    path = run_dir / "artifacts" / "equity.csv"
    df = pd.read_csv(path, index_col=0, parse_dates=True)
    for col in ("equity", "nav", "value"):
        if col in df.columns:
            return df[col]
    raise ValueError(
        f"equity.csv must contain an equity/nav/value column; got {list(df.columns)}"
    )


def _load_trades(run_dir: Path) -> List[TradeRecord]:
    """Load trades from artifacts/trades.csv and convert to TradeRecord list."""
    path = run_dir / "artifacts" / "trades.csv"
    df = pd.read_csv(path)
    if df.empty:
        return []

    # trades.csv has entry+exit row pairs; extract exit rows (they have pnl != 0)
    trades = []
    exit_rows = df[df["pnl"] != 0].reset_index(drop=True)
    for _, row in exit_rows.iterrows():
        trades.append(
            TradeRecord(
                symbol=str(row.get("code", "")),
                direction=1 if row.get("side") == "sell" else -1,
                entry_price=0.0,
                exit_price=float(row.get("price", 0)),
                entry_time=pd.Timestamp(row.get("timestamp", "2000-01-01")),
                exit_time=pd.Timestamp(row.get("timestamp", "2000-01-01")),
                size=float(row.get("qty", 0)),
                leverage=1.0,
                pnl=float(row.get("pnl", 0)),
                pnl_pct=float(row.get("return_pct", 0)),
                exit_reason=str(row.get("reason", "signal")),
                holding_bars=int(row.get("holding_days", 0)),
                commission=0.0,
            )
        )
    return trades


def _parse_run_dir(argv: List[str]) -> Path:
    """Validate CLI input and return a usable run directory path."""
    if len(argv) < 2:
        raise SystemExit("Usage: python -m backtest.validation <run_dir>")

    raw_run_dir = argv[1]
    if not raw_run_dir.strip():
        raise SystemExit("run_dir must be a non-empty path")
    if "\0" in raw_run_dir:
        raise SystemExit("Invalid run_dir path: embedded NUL byte")

    try:
        run_dir = Path(raw_run_dir).expanduser()
        exists = run_dir.exists()
        is_dir = run_dir.is_dir() if exists else False
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(f"Invalid run_dir path: {exc}") from exc

    if not exists:
        raise SystemExit(f"run_dir does not exist: {run_dir}")
    if not is_dir:
        raise SystemExit(f"run_dir is not a directory: {run_dir}")
    return run_dir


def _json_safe(value: Any) -> Any:
    """Return a JSON-strict copy of validation results."""
    if isinstance(value, np.ndarray):
        return [_json_safe(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def write_validation_json(path: Path, results: Dict[str, Any]) -> Dict[str, Any]:
    """Write validation results to ``path`` as strict, RFC-8259 JSON.

    A validation metric can be non-finite (e.g. a Sharpe computed from a path
    whose equity touches zero), and ``json.dumps`` emits bare ``NaN`` /
    ``Infinity`` tokens for those by default (``allow_nan=True``) — tokens that
    strict parsers reject. Sanitize with :func:`_json_safe` (non-finite → null)
    and serialize with ``allow_nan=False`` so every writer of
    ``artifacts/validation.json`` produces the same valid JSON. Returns the
    sanitized payload that was written.
    """
    safe_results = _json_safe(results)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(safe_results, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return safe_results


def main(run_dir: Path) -> Dict[str, Any]:
    """Run all three validations on existing backtest artifacts.

    Reads equity.csv, trades.csv, and config.json from run_dir.

    Args:
        run_dir: Directory with artifacts/ subdirectory.

    Returns:
        Validation results dict.
    """
    # Load config for initial_cash
    config_path = run_dir / "config.json"
    if config_path.exists():
        config = json.loads(config_path.read_text(encoding="utf-8"))
    else:
        config = {}
    initial_capital = config.get("initial_cash", 1_000_000)

    equity = _load_equity(run_dir)
    trades = _load_trades(run_dir)

    results = run_validation({"validation": METHOD_CONFIG}, equity, trades, initial_capital)

    out = run_dir / "artifacts" / "validation.json"
    safe_results = write_validation_json(out, results)

    print(json.dumps(safe_results, indent=2, allow_nan=False))
    return safe_results


if __name__ == "__main__":
    import sys

    main(_parse_run_dir(sys.argv))
