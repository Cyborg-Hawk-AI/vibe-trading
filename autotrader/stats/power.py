"""Workstream C: statistical power, minimum detectable effects and sample adequacy.

Effects are per-period Sharpe-unit means (mu / sigma) unless stated. Analytical IID
references use the noncentral t; dependence-aware power is simulated with the HAC test.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import optimize, stats

from autotrader.stats.protocol import PROTOCOL
from autotrader.stats.returns import StatisticalRefusal

ALPHA = PROTOCOL["thresholds"]["alpha_one_sided"]


def iid_power(effect: float, n: int, alpha: float = ALPHA, *, sided: str = "one") -> float:
    """Exact IID Gaussian power of the t-test for standardized effect mu/sigma."""
    if type(n) is not int or n < 2 or not math.isfinite(effect) or not 0 < alpha < 1 or sided not in {"one", "two"}:
        raise StatisticalRefusal("unavailable", "Invalid IID power configuration")
    df, nc = n - 1, effect * math.sqrt(n)
    if sided == "one":
        return float(stats.nct.sf(stats.t.ppf(1 - alpha, df), df, nc))
    crit = stats.t.ppf(1 - alpha / 2, df)
    return float(stats.nct.sf(crit, df, nc) + stats.nct.cdf(-crit, df, nc))


def minimum_detectable_effect(n: int, power: float, alpha: float = ALPHA, *, sided: str = "one",
                              dependence_factor: float = 1.0) -> float:
    """Smallest standardized effect with the stated power; dependence_factor = LRV / variance."""
    n_eff = max(2.0, n / dependence_factor)
    return float(optimize.brentq(lambda e: iid_power(e, int(round(n_eff)), alpha, sided=sided) - power,
                                 1e-9, 10.0))


def required_observations(effect: float, power: float, alpha: float = ALPHA, *, dependence_factor: float = 1.0) -> int:
    if effect <= 0:
        raise StatisticalRefusal("unavailable", "Effect must be positive")
    n = 2
    while iid_power(effect, n, alpha) < power:
        n = int(n * 1.25) + 1
        if n > 10_000_000:
            raise StatisticalRefusal("insufficient_evidence", "Required sample exceeds any feasible history")
    low = max(2, int(n / 1.25) - 1)
    while low < n:
        mid = (low + n) // 2
        if iid_power(effect, mid, alpha) < power:
            low = mid + 1
        else:
            n = mid
    return max(2, int(math.ceil(n * dependence_factor)))


def minimum_track_record_length(sharpe: float, sharpe_star: float, skew: float, kurtosis: float,
                                alpha: float = ALPHA) -> float:
    """Bailey & López de Prado (2012) MinTRL in periods; ``kurtosis`` is non-excess (Gaussian = 3)."""
    if sharpe <= sharpe_star:
        return math.inf
    z = stats.norm.ppf(1 - alpha)
    return 1.0 + (1.0 - skew * sharpe + (kurtosis - 1.0) / 4.0 * sharpe ** 2) * (z / (sharpe - sharpe_star)) ** 2


def ci_half_width(n: int, confidence: float = 0.95, dependence_factor: float = 1.0) -> float:
    """Half-width of a CI for the standardized mean, in Sharpe units per period."""
    return float(stats.norm.ppf(0.5 + confidence / 2) * math.sqrt(dependence_factor / n))


def ar1_dependence_factor(rho: float) -> float:
    """LRV / variance for an AR(1) process: (1 + rho) / (1 - rho)."""
    return (1 + rho) / (1 - rho)


def simulated_power(effect: float, n: int, rho: float, *, replications: int, seed: int,
                    alpha: float = ALPHA) -> dict:
    """Dependence-aware power of the HAC test on AR(1) Gaussian returns, with Monte Carlo SE."""
    from autotrader.stats.inference import hac_mean_test

    rng = np.random.default_rng(seed)
    rejections = refusals = 0
    scale = math.sqrt(1 - rho ** 2)
    for _ in range(replications):
        e = rng.normal(0.0, scale, n)
        x = np.empty(n)
        x[0] = rng.normal()
        for t in range(1, n):
            x[t] = rho * x[t - 1] + e[t]
        try:
            rejections += hac_mean_test(x + effect)["p_value"] <= alpha
        except StatisticalRefusal:
            refusals += 1
    power = rejections / replications
    return {"effect": effect, "n": n, "rho": rho, "power": power, "mc_se": math.sqrt(power * (1 - power) / replications),
            "refusals": refusals, "replications": replications, "seed": seed}


def interpret_nonsignificance(ci_upper: float, threshold: float) -> str:
    """Insufficient evidence is not evidence of absence; only a bounded CI supports the latter."""
    return "evidence_effect_below_threshold" if ci_upper < threshold else "insufficient_evidence"


def available_training_durations(cfg=None) -> list[dict]:
    """Training-partition sample sizes from calendars only (no observations are read)."""
    import exchange_calendars as xcals

    from autotrader.config import PipelineConfig
    from autotrader.strategy_space import BARS_PER_YEAR

    cfg = cfg or PipelineConfig()
    start, end = cfg.data.partition_bounds("train")
    sessions = len(xcals.get_calendar("XNYS").sessions_in_range(start, pd.Timestamp(end) - pd.Timedelta(days=1)))
    days = (pd.Timestamp(end) - pd.Timestamp(start)).days
    rows = []
    for interval, per_year in BARS_PER_YEAR.items():
        for kind, base, unit in (("equity", sessions, 252.0), ("crypto", days, 365.0)):
            rows.append({"interval": interval, "market": kind, "calendar_days": days,
                         "bars_upper_bound": int(round(base * per_year[kind] / unit)), "sessions_or_days": base,
                         "years": days / 365.25})
    return rows


def power_report(out_dir: Path, *, seed: int, replications: int = 1000) -> dict:
    """Power curves and MDE tables across economically relevant annual Sharpe ratios."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out_dir.mkdir(parents=True, exist_ok=True)
    durations = pd.DataFrame(available_training_durations())
    durations.to_csv(out_dir / "training_durations.csv", index=False)
    from autotrader.config import PipelineConfig
    from autotrader.scored_cohort import build_scored_cohort

    cohort = build_scored_cohort("1D", ["AAPL.US"], PipelineConfig())
    daily_n = cohort.specification["scored_bars"]
    annual_sharpes = [0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0]
    rows = []
    for years, n in ((daily_n / 252, daily_n), (1, 252), (3, 756), (5, 1260)):
        for rho in (0.0, 0.3):
            factor = ar1_dependence_factor(rho)
            for sr in annual_sharpes:
                effect = sr / math.sqrt(252)
                rows.append({"years": round(years, 2), "n": n, "rho": rho, "annual_sharpe": sr,
                             "iid_power_one_sided": iid_power(effect, n),
                             "dependence_adjusted_power": iid_power(effect, max(2, int(n / factor))),
                             "iid_power_two_sided": iid_power(effect, n, sided="two"),
                             "min_track_record_years": minimum_track_record_length(effect, 0.0, 0.0, 3.0) * factor / 252})
    table = pd.DataFrame(rows)
    table.to_csv(out_dir / "power_table.csv", index=False)
    mde = pd.DataFrame([{"n": n, "rho": rho, "power": p,
                         "mde_annual_sharpe": minimum_detectable_effect(n, p, dependence_factor=ar1_dependence_factor(rho))
                         * math.sqrt(252),
                         "ci95_half_width_annual_sharpe": ci_half_width(n, dependence_factor=ar1_dependence_factor(rho))
                         * math.sqrt(252)}
                        for n in (daily_n, 252, 756, 1260) for rho in (0.0, 0.3) for p in (0.5, 0.8)])
    mde.to_csv(out_dir / "mde_table.csv", index=False)
    sims = pd.DataFrame([simulated_power(sr / math.sqrt(252), daily_n, rho, replications=replications,
                                         seed=seed + i) | {"annual_sharpe": sr}
                         for i, (sr, rho) in enumerate((s, r) for s in (0.0, 1.0, 2.0, 3.0) for r in (0.0, 0.3))])
    sims.to_csv(out_dir / "simulated_power_training_daily.csv", index=False)
    fig, ax = plt.subplots(figsize=(7, 4.5))
    grid = np.linspace(0, 3.5, 71)
    for n, label in ((daily_n, f"training span (n={daily_n})"), (756, "3 years"), (1260, "5 years")):
        ax.plot(grid, [iid_power(s / math.sqrt(252), n) for s in grid], label=f"IID, {label}")
        ax.plot(grid, [iid_power(s / math.sqrt(252), int(n / ar1_dependence_factor(0.3))) for s in grid],
                linestyle="--", label=f"AR(1) rho=0.3, {label}")
    ax.errorbar(sims["annual_sharpe"], sims["power"], yerr=3 * sims["mc_se"], fmt="o", color="k",
                label="simulated HAC (training span, ±3 MC SE)")
    ax.set_xlabel("True annual Sharpe ratio (daily returns)")
    ax.set_ylabel("Power, one-sided alpha = 0.05")
    ax.set_title("Power of the mean-return test by history length")
    ax.legend(fontsize=7)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out_dir / "power_curves.png", dpi=130)
    plt.close(fig)
    return {"training_daily_n": daily_n, "files": sorted(p.name for p in out_dir.iterdir())}
