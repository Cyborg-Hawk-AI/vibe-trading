"""Workstream A: canonical return series, estimands and dependence-aware risk.

All functions are deterministic. Undefined statistics raise ``StatisticalRefusal``
with a governance status instead of returning misleading numbers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from autotrader.stats.protocol import PROTOCOL

DAYS_PER_YEAR = 365.25


class StatisticalRefusal(ValueError):
    """A statistic is undefined or its prerequisites are violated."""

    def __init__(self, status: str, reason: str):
        if status not in PROTOCOL["governance"]["statuses"]:
            raise ValueError(f"Unknown governance status {status!r}")
        super().__init__(f"{status}: {reason}")
        self.status, self.reason = status, reason


@dataclass(frozen=True)
class ReturnSeries:
    """Net periodic returns on a scored grid, including the first return from initial capital."""

    initial_capital: float
    equity: np.ndarray            # E_1..E_n
    timestamps: pd.DatetimeIndex  # mark times of E_1..E_n
    fees: float = 0.0
    financing: float = 0.0
    trade_net_pnl: tuple = field(default_factory=tuple)

    opening_timestamp: pd.Timestamp | None = None

    def __post_init__(self):
        equity = np.array(self.equity, dtype=float, copy=True)
        equity.setflags(write=False)
        object.__setattr__(self, "equity", equity)
        if not (isinstance(self.initial_capital, (int, float)) and math.isfinite(self.initial_capital)
                and self.initial_capital > 0):
            raise StatisticalRefusal("unavailable", "Initial capital must be finite and positive")
        if equity.ndim != 1 or not len(equity) or len(equity) != len(self.timestamps):
            raise StatisticalRefusal("unavailable", "Equity marks and timestamps differ in length")
        if not np.isfinite(equity).all():
            raise StatisticalRefusal("unavailable", "Non-finite equity mark")
        if (self.timestamps.hasnans or not self.timestamps.is_unique
                or not self.timestamps.is_monotonic_increasing):
            raise StatisticalRefusal("unavailable", "Timestamps are not chronological")

    @property
    def insolvent(self) -> bool:
        return bool((self.equity <= 0).any())

    @property
    def returns(self) -> np.ndarray:
        if self.insolvent:
            raise StatisticalRefusal("assumption_violation", "Equity reached zero or below (insolvency)")
        marks = np.r_[self.initial_capital, self.equity]
        return marks[1:] / marks[:-1] - 1.0

    @property
    def periods_per_year(self) -> float:
        return periods_per_year(self.timestamps, opening_timestamp=self.opening_timestamp)

    @classmethod
    def from_evidence(cls, evidence: dict) -> "ReturnSeries":
        """Build from retained managed execution evidence (``execution_evidence.completed``)."""
        if evidence.get("status") != "completed":
            raise StatisticalRefusal("unavailable", "Execution evidence is not completed")
        lead = evidence["cohort"]["lead_bars"]
        grid = evidence["grid"][lead:]
        rows = evidence["observations"]
        if not grid or len(grid) != len(rows):
            raise StatisticalRefusal("unavailable", "Observations do not cover the scored grid")
        stamps = pd.DatetimeIndex(pd.to_datetime([row[2] for row in grid], utc=True))
        opens, trades = {}, []
        for event in evidence.get("events", []):
            if event["kind"] == "entry":
                opens[event["symbol"]] = (event, 0.0)
            elif event["kind"] == "financing" and event["symbol"] in opens:
                entry, financing = opens[event["symbol"]]
                opens[event["symbol"]] = (entry, financing + event["cost"])
            elif event["kind"] == "exit" and event["symbol"] in opens:
                entry, financing = opens.pop(event["symbol"])
                trades.append(event["gross_pnl"] - entry.get("fee", 0.0) - event.get("fee", 0.0) - financing)
        last = rows[-1] if rows else {}
        return cls(float(evidence["initial_equity"]), np.array([row["equity"] for row in rows], dtype=float),
                   stamps, fees=float(last.get("fees", 0.0)), financing=float(last.get("financing", 0.0)),
                   trade_net_pnl=tuple(trades), opening_timestamp=pd.Timestamp(grid[0][1]))


def periods_per_year(timestamps: pd.DatetimeIndex, *, opening_timestamp=None) -> float:
    """Observed frequency; no opening timestamp yields a mark-spacing diagnostic."""
    if len(timestamps) < 2:
        raise StatisticalRefusal("insufficient_evidence", "At least two marks are needed for a frequency")
    start = timestamps[0] if opening_timestamp is None else opening_timestamp
    if opening_timestamp is not None and (pd.isna(start) or start >= timestamps[0]):
        raise StatisticalRefusal("unavailable", "Opening equity must precede the first mark")
    years = (timestamps[-1] - start).total_seconds() / (DAYS_PER_YEAR * 86400)
    if years <= 0:
        raise StatisticalRefusal("unavailable", "Non-positive elapsed calendar time")
    return (len(timestamps) - (opening_timestamp is None)) / years


def per_period_rate(annual: float, periods: float) -> float:
    """Compounded per-period equivalent of an annual rate."""
    return (1.0 + annual) ** (1.0 / periods) - 1.0


def check_series(x, *, minimum=None) -> np.ndarray:
    """Validate an analysis series; refuse undefined inputs explicitly."""
    x = np.asarray(x, dtype=float)
    floor = PROTOCOL["prerequisites"]["min_observations"] if minimum is None else minimum
    if x.ndim != 1:
        raise StatisticalRefusal("unavailable", "Series must be one-dimensional")
    if not np.isfinite(x).all():
        raise StatisticalRefusal("unavailable", "Missing or non-finite observations")
    if len(x) < floor:
        raise StatisticalRefusal("insufficient_evidence", f"{len(x)} observations < {floor}")
    if np.var(x) <= PROTOCOL["prerequisites"]["min_variance"]:
        raise StatisticalRefusal("unavailable", "Zero variance")
    return x


def autocorrelation(x, lag: int) -> float:
    x = np.asarray(x, dtype=float) - np.mean(x)
    denominator = float(x @ x)
    if denominator <= 0 or lag >= len(x):
        return 0.0
    return float(x[lag:] @ x[:-lag]) / denominator if lag else 1.0


def autocovariances(x, max_lag: int) -> np.ndarray:
    x = np.asarray(x, dtype=float) - np.mean(x)
    n = len(x)
    return np.array([float(x[k:] @ x[:n - k]) / n for k in range(max_lag + 1)])


def newey_west_bandwidth(n: int) -> int:
    """Newey & West (1994) rule of thumb for the Bartlett kernel."""
    return int(math.floor(4.0 * (n / 100.0) ** (2.0 / 9.0)))


def andrews_bandwidth(x) -> int:
    """Andrews (1991) AR(1) plug-in bandwidth for the Bartlett kernel."""
    n = len(x)
    rho = float(np.clip(autocorrelation(x, 1), -0.97, 0.97))
    alpha1 = 4.0 * rho ** 2 / ((1 - rho) ** 2 * (1 + rho) ** 2)
    return int(min(n - 1, math.floor(1.1447 * (alpha1 * n) ** (1.0 / 3.0))))


def long_run_variance(x, bandwidth: int | None = None) -> float:
    """Newey–West (Bartlett kernel) long-run variance, 1/n autocovariances."""
    x = np.asarray(x, dtype=float)
    lag = newey_west_bandwidth(len(x)) if bandwidth is None else int(bandwidth)
    lag = max(0, min(lag, len(x) - 1))
    gamma = autocovariances(x, lag)
    weights = 1.0 - np.arange(1, lag + 1) / (lag + 1.0)
    return float(gamma[0] + 2.0 * (weights @ gamma[1:])) if lag else float(gamma[0])


def finite_horizon_additive_variance(x, horizon: int) -> float:
    """Plug-in finite-horizon variance of summed, un-compounded returns."""
    x = check_series(x, minimum=2)
    if type(horizon) is not int or not 1 <= horizon <= len(x):
        raise StatisticalRefusal("unavailable", "Horizon must fit the observed grid")
    gamma = autocovariances(x, horizon - 1)
    return float(horizon * gamma[0] + 2 * (np.arange(horizon - 1, 0, -1) @ gamma[1:]))


def effective_sample_size(x, bandwidth: int | None = None) -> float:
    """n * sigma^2 / LRV; refuses when the long-run variance is not positive."""
    lrv = long_run_variance(x, bandwidth)
    if lrv <= 0:
        raise StatisticalRefusal("assumption_violation", "Non-positive long-run variance")
    return len(x) * float(np.var(x)) / lrv


def max_drawdown(initial_capital: float, equity) -> float:
    marks = np.r_[initial_capital, np.asarray(equity, dtype=float)]
    peaks = np.maximum.accumulate(marks)
    return float(np.max(1.0 - marks / peaks))


def sharpe(x) -> float:
    x = check_series(x, minimum=2)
    return float(np.mean(x) / np.std(x, ddof=1))


def sortino(r, target) -> float:
    r = np.asarray(r, dtype=float)
    shortfall = np.minimum(r - target, 0.0)
    downside = math.sqrt(float(np.mean(shortfall ** 2)))
    if downside <= 0:
        raise StatisticalRefusal("unavailable", "Downside deviation is zero; Sortino undefined")
    return float(np.mean(r - target) / downside)


def sharpe_influence(x) -> np.ndarray:
    """Influence function of the Sharpe ratio: psi_t = z_t - SR/2 * (z_t^2 - 1)."""
    x = np.asarray(x, dtype=float)
    mu, sigma = np.mean(x), np.std(x)
    z = (x - mu) / sigma
    return z - (mu / sigma) / 2.0 * (z ** 2 - 1.0)


def sharpe_standard_error(x, bandwidth: int | None = None, *, dependent: bool = True) -> float:
    """Asymptotic SE of the per-period Sharpe; HAC on the influence function when dependent."""
    psi = sharpe_influence(x)
    variance = long_run_variance(psi, bandwidth) if dependent else float(np.var(psi))
    if variance <= 0:
        raise StatisticalRefusal("assumption_violation", "Non-positive Sharpe variance")
    return math.sqrt(variance / len(x))


def summarize(series: ReturnSeries, benchmark: np.ndarray | None = None, rf_annual: float | None = None) -> dict:
    """Descriptive estimands with explicit annualization labels. Never inferential."""
    rf_annual = PROTOCOL["conventions"]["rf_annual"] if rf_annual is None else rf_annual
    r = series.returns
    periods = series.periods_per_year
    rf = per_period_rate(rf_annual, periods)
    x = r - rf
    out = {
        "n": len(r), "periods_per_year": periods, "rf_annual": rf_annual,
        "mean_return": float(np.mean(r)),
        "arithmetic_annual_return": float(np.mean(r) * periods),
        "realized_compounded_annual_growth": (float((series.equity[-1] / series.initial_capital)
                                                   ** (periods / len(r)) - 1.0)
                                              if series.opening_timestamp is not None else None),
        "total_return": float(series.equity[-1] / series.initial_capital - 1.0),
        "volatility": float(np.std(r, ddof=1)),
        "volatility_annual_iid_scaled": float(np.std(r, ddof=1) * math.sqrt(periods)),
        "max_drawdown": max_drawdown(series.initial_capital, series.equity),
        "fees": series.fees, "financing": series.financing,
        "trade_count": len(series.trade_net_pnl),
        "trade_expectancy_fraction_of_capital": (float(np.mean(series.trade_net_pnl)) / series.initial_capital
                                                 if series.trade_net_pnl else None),
        "lag1_autocorrelation": autocorrelation(r, 1),
    }
    for name, compute in (
        ("sharpe", lambda: sharpe(x)),
        ("sortino", lambda: sortino(r, rf)),
        ("long_run_volatility_annual", lambda: math.sqrt(max(long_run_variance(r), 0.0) * periods)),
        ("effective_sample_size", lambda: effective_sample_size(r)),
        ("sharpe_annual_iid_scaled", lambda: sharpe(x) * math.sqrt(periods)),
        ("sharpe_annual_long_run", lambda: float(np.mean(x)) * periods
            / math.sqrt(long_run_variance(x) * periods) if long_run_variance(x) > 0 else None),
    ):
        try:
            out[name] = compute()
        except StatisticalRefusal as refusal:
            out[name] = None
            out[f"{name}_status"] = refusal.status
    if benchmark is not None:
        benchmark = np.asarray(benchmark, dtype=float)
        if benchmark.shape != r.shape:
            raise StatisticalRefusal("unavailable", "Benchmark returns are not aligned to the scored grid")
        d = r - benchmark
        out["benchmark_relative_mean"] = float(np.mean(d))
        out["benchmark_relative_annual_arithmetic"] = float(np.mean(d) * periods)
    return out
