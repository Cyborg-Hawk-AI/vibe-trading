"""Phase 2A.0.7 model-to-data dependency matrix and fail-closed compatibility check.

Yaz Barakat's Phase 2B-2I model library is not on research-validation-v2 (no commits as of 2026-12-14),
so these are DATA-SIDE requirements per model family, written against PHASE_2A_DATA_INTERFACES.md. When the
library lands, each model declares its own requirements and this check consumes them unchanged.
A model never substitutes an unavailable field or fabricates observations: unmet requirements refuse.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

OHLCV = ("open", "high", "low", "close", "volume")


@dataclass(frozen=True)
class Requirement:
    family: str
    fields: tuple[str, ...]
    frequencies: tuple[str, ...]
    min_history: int  # periods
    min_instruments: int
    calendars: tuple[str, ...]
    needs_liquidity: bool
    needs_factors: bool
    max_missing_fraction: float
    availability: str
    statistics: str
    costs: str


R = Requirement
MATRIX: tuple[Requirement, ...] = (
    R("causal_features", OHLCV, ("1d", "1h"), 210, 1, ("XNYS", "24x7"), False, False, 0.02,
      "bar close known at bar end; features use only completed bars", "none (transformation)", "none"),
    R("classical_return_forecast", ("close",), ("1d", "1h"), 504, 1, ("XNYS", "24x7"), False, False, 0.02,
      "forecast at t uses data <= t; label from t+1", "D2 mean (dev-supported) on out-of-sample forecast returns", "turnover-based"),
    R("momentum_reversal", ("close", "volume"), ("1d",), 504, 20, ("XNYS", "24x7"), True, False, 0.02,
      "point-in-time universe required for cross-section", "D2 mean; BH/BY across signals", "turnover-based, spread"),
    R("autoregressive", ("close",), ("1d", "1h"), 504, 1, ("XNYS", "24x7"), False, False, 0.0,
      "contiguous grid; no imputation", "D2 mean on forecast-implied strategy", "turnover-based"),
    R("mean_reversion", ("close",), ("1d", "1h"), 504, 2, ("XNYS", "24x7"), True, False, 0.02,
      "synchronised closes across legs", "D2 mean", "two-leg spread and impact"),
    R("volatility_estimators", OHLCV[:4], ("1d", "1h"), 252, 1, ("XNYS", "24x7"), False, False, 0.05,
      "range estimators need true OHLC (not mid-quote bars)", "descriptive", "none"),
    R("covariance_estimators", ("close",), ("1d",), 504, 10, ("XNYS",), False, False, 0.02,
      "common calendar; no forward-filled prices across venues", "descriptive", "none"),
    R("factor_models", ("close",), ("1d",), 1000, 1, ("XNYS",), False, True, 0.0,
      "factor returns aligned to the same periods; factor publication lag recorded", "ALPHA_EWC_T (dev-supported)",
      "net-of-cost strategy returns"),
    R("cointegration", ("close",), ("1d",), 1000, 2, ("XNYS", "24x7"), True, False, 0.0,
      "same venue/calendar for both legs", "exploratory (no qualified procedure)", "two-leg"),
    R("regime_models", ("close",), ("1d",), 1000, 1, ("XNYS", "24x7"), False, False, 0.02,
      "filtered (not smoothed) states only", "exploratory", "turnover-based"),
    R("machine_learning", OHLCV, ("1d", "1h"), 1000, 1, ("XNYS", "24x7"), True, False, 0.02,
      "purge/embargo >= label horizon; single-use holdout", "HOLDOUT (dev-supported) only", "turnover-based"),
    R("portfolio_optimization", ("close", "volume"), ("1d",), 504, 10, ("XNYS",), True, False, 0.02,
      "point-in-time universe; no survivorship", "D2 mean on portfolio returns", "per-asset contract"),
    R("genetic_optimization", OHLCV, ("1d", "1h"), 1000, 1, ("XNYS", "24x7"), True, False, 0.02,
      "every evaluated individual registered within max_evaluations", "HOLDOUT only; search budget registered", "turnover-based"),
    R("benchmarking_simulation", ("close",), ("1d", "1h"), 252, 1, ("XNYS", "24x7"), True, False, 0.02,
      "execution at next available price, never the signal bar close", "descriptive", "economics.round_trip_cost"),
)


class DataRequirementRefusal(ValueError):
    pass


def requirement(family: str) -> Requirement:
    for r in MATRIX:
        if r.family == family:
            return r
    raise DataRequirementRefusal(f"no data requirements declared for {family!r}")


def check(family: str, dataset: dict) -> dict:
    """dataset: {fields, frequency, periods, instruments, calendar, missing_fraction, has_liquidity, has_factors,
    survivorship_free, true_ohlc}. Refuses on the first unmet requirement list (all reasons reported)."""
    r = requirement(family)
    reasons = []
    missing = [f for f in r.fields if f not in dataset.get("fields", ())]
    if missing:
        reasons.append(f"missing fields {missing}")
    if dataset.get("frequency") not in r.frequencies:
        reasons.append(f"frequency {dataset.get('frequency')!r} not in {r.frequencies}")
    if dataset.get("periods", 0) < r.min_history:
        reasons.append(f"history {dataset.get('periods', 0)} < {r.min_history} periods")
    if dataset.get("instruments", 0) < r.min_instruments:
        reasons.append(f"instruments {dataset.get('instruments', 0)} < {r.min_instruments}")
    if dataset.get("calendar") not in r.calendars:
        reasons.append(f"calendar {dataset.get('calendar')!r} not supported")
    if dataset.get("missing_fraction", 1.0) > r.max_missing_fraction:
        reasons.append(f"missing fraction {dataset.get('missing_fraction', 1.0)} > {r.max_missing_fraction}")
    if r.needs_liquidity and not dataset.get("has_liquidity"):
        reasons.append("liquidity information (volume/spread) required")
    if r.needs_factors and not dataset.get("has_factors"):
        reasons.append("aligned factor returns required")
    if r.min_instruments >= 10 and not dataset.get("survivorship_free"):
        reasons.append("cross-sectional model on a survivorship-biased universe")
    if family == "volatility_estimators" and not dataset.get("true_ohlc", False):
        reasons.append("range estimators need trade OHLC, not mid-quote bars")
    return {"family": family, "compatible": not reasons, "reasons": reasons}


# Planned (not acquired) datasets, from the unsigned 2026-12-14 proposals.
PLANNED = {
    "alpaca_equities_daily": {"fields": OHLCV + ("vwap", "trade_count"), "frequency": "1d", "periods": 2012,
                              "instruments": 141, "calendar": "XNYS", "missing_fraction": 0.0, "has_liquidity": True,
                              "has_factors": False, "survivorship_free": False, "true_ohlc": True},
    "alpaca_crypto_daily": {"fields": OHLCV + ("vwap", "trade_count"), "frequency": "1d", "periods": 1095,
                            "instruments": 24, "calendar": "24x7", "missing_fraction": 0.0, "has_liquidity": True,
                            "has_factors": False, "survivorship_free": False, "true_ohlc": False},
}


def matrix_document() -> dict:
    rows = []
    for r in MATRIX:
        row = asdict(r)
        row["planned_compatibility"] = {name: check(r.family, d) for name, d in PLANNED.items()}
        row["data_status"] = "awaiting acquisition"
        rows.append(row)
    return {"version": 1, "library_status": "Phase 2B-2I library not present on research-validation-v2 (2026-12-14)",
            "planned_compatibility_basis": "unsigned proposals; missing_fraction and liquidity assumed until measured",
            "models": rows}
