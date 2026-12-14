"""Phase 2A.0.4 prospective statistical sufficiency: effective sample size, power, minimum detectable effect.

PROSPECTIVE FEASIBILITY ONLY. Inputs are the planned (signed-proposal) cohorts and stated dependence/volatility
assumptions, not acquired data. The inference procedure is D2 (EWC t, nu = floor(0.4 n^(2/3))), which is
development-supported for n in {252, 504, 1000} and NOT independently qualified (Phase 1C closeout). Analytical
approximations; no Monte Carlo. Replace assumptions with estimates from acquired data before registering a study.
"""

from __future__ import annotations

import math

from scipy import optimize, stats

from autotrader import economics

D2_SUPPORTED_N = (252, 504, 1000)
STATISTICAL_STATUS = "D2 development-supported (not qualified); results are prospective feasibility, exploratory"


def ewc_nu(n: int) -> int:
    nu = int(math.floor(0.4 * n ** (2 / 3)))
    while 1000 * (nu + 1) ** 3 <= 64 * n * n:  # exact integer rule used by D2
        nu += 1
    while 1000 * nu ** 3 > 64 * n * n:
        nu -= 1
    return nu


def lrv_ratio_ar1(rho: float) -> float:
    """Omega / gamma0 for an AR(1) series."""
    if not -1 < rho < 1:
        raise ValueError("AR(1) coefficient must lie in (-1, 1)")
    return (1 + rho) / (1 - rho)


def lrv_ratio_overlap(h: int) -> float:
    """Omega / gamma0 for h-period overlapping sums of white noise sampled every period."""
    if h < 1:
        raise ValueError("horizon must be >= 1")
    return float(h)


def effective_n(n: int, lrv_ratio: float) -> float:
    """n_eff = n * gamma0 / Omega."""
    return n / lrv_ratio


def effective_cross_section(k: int, avg_corr: float) -> float:
    """Effective number of instruments for an equal-weight average: K / (1 + (K-1) rho)."""
    return k / (1 + (k - 1) * avg_corr)


def critical(n: int, alpha: float) -> float:
    return float(stats.t.isf(alpha, ewc_nu(n)))


def mde_standardized(n: int, *, lrv_ratio: float = 1.0, alpha: float = 0.05, power: float = 0.8) -> float:
    """Minimum detectable mean in units of the marginal sd (one-sided EWC t): (t_a + t_b) sqrt(Omega/(gamma0 n))."""
    nu = ewc_nu(n)
    return (stats.t.isf(alpha, nu) + stats.t.isf(1 - power, nu)) * math.sqrt(lrv_ratio / n)


def power_at(effect_sd: float, n: int, *, lrv_ratio: float = 1.0, alpha: float = 0.05) -> float:
    """Approximate power: noncentral t with ncp = effect * sqrt(n / ratio)."""
    nu = ewc_nu(n)
    return float(stats.nct.sf(stats.t.isf(alpha, nu), nu, effect_sd * math.sqrt(n / lrv_ratio)))


def mde_sharpe_annual(n: int, periods_per_year: float, **kw) -> float:
    """Minimum detectable annualized Sharpe of a strategy return series (mean test, small-SR approximation)."""
    return mde_standardized(n, **kw) * math.sqrt(periods_per_year)


def mde_sharpe_estimand(n: int, periods_per_year: float, sr_null: float = 0.0, **kw) -> float:
    """MDE for the Sharpe estimand itself: influence variance (1 + SR^2/2) under Gaussian returns."""
    sr = sr_null / math.sqrt(periods_per_year)
    return mde_standardized(n, **kw) * math.sqrt(1 + sr * sr / 2) * math.sqrt(periods_per_year)


def mde_alpha(n: int, sigma_resid: float, factor_sharpes: tuple[float, ...], *, lrv_ratio: float = 1.0,
              alpha: float = 0.05, power: float = 0.8) -> float:
    """Minimum detectable per-period alpha with estimated loadings: Var(IF) = s_e^2 (1 + theta' theta), theta =
    per-period factor Sharpe ratios (orthogonalized; hypothetical design unless estimated)."""
    inflation = 1 + sum(s * s for s in factor_sharpes)
    return mde_standardized(n, lrv_ratio=lrv_ratio, alpha=alpha, power=power) * sigma_resid * math.sqrt(inflation)


def n_required(target_sd: float, *, lrv_ratio: float = 1.0, alpha: float = 0.05, power: float = 0.8) -> int:
    """Smallest n with MDE <= target (in marginal-sd units)."""
    if target_sd <= 0:
        raise ValueError("target must be positive")
    f = lambda n: mde_standardized(int(n), lrv_ratio=lrv_ratio, alpha=alpha, power=power) - target_sd  # noqa: E731
    hi = 64
    while f(hi) > 0:
        hi *= 2
        if hi > 1e9:
            raise ValueError("unreachable")
    return int(math.ceil(optimize.brentq(f, max(16, hi // 2), hi))) + 1


# ---------------------------------------------------------------- planned cohorts
# From the unsigned 2026-12-14 proposals (ops/acquisition/build_proposals.py); not acquired.
TRADING_DAYS_2016_2023 = 2012
CRYPTO_DAYS_2021_2023 = 1095
COHORTS = [
    {"cohort": "US equities daily", "asset_class": "equities", "frequency": "1d", "periods_per_year": 252,
     "n": TRADING_DAYS_2016_2023, "instruments": 141, "provider": "alpaca_stocks (SIP)", "liquidity_class": "US_EQUITY_LARGE",
     "venue": "ALPACA_US_EQUITY", "returns": True, "limits": "current-ticker universe (survivorship-biased); IPOs after 2016 shorter"},
    {"cohort": "US ETFs daily", "asset_class": "etfs", "frequency": "1d", "periods_per_year": 252,
     "n": TRADING_DAYS_2016_2023, "instruments": 24, "provider": "alpaca_stocks (SIP)", "liquidity_class": "US_ETF_LIQUID",
     "venue": "ALPACA_US_EQUITY", "returns": True, "limits": "surviving ETFs only"},
    {"cohort": "US equities hourly (regular session)", "asset_class": "equities", "frequency": "1h", "periods_per_year": 252 * 7,
     "n": TRADING_DAYS_2016_2023 * 7, "instruments": 141, "provider": "alpaca_stocks (SIP)", "liquidity_class": "US_EQUITY_LARGE",
     "venue": "ALPACA_US_EQUITY", "returns": True, "limits": "hourly bars include extended hours; session filter required"},
    {"cohort": "Crypto spot daily", "asset_class": "crypto", "frequency": "1d", "periods_per_year": 365,
     "n": CRYPTO_DAYS_2021_2023, "instruments": 24, "provider": "alpaca_crypto", "liquidity_class": "CRYPTO_MAJOR",
     "venue": "ALPACA_CRYPTO", "returns": True, "limits": "Alpaca venue from 2021 only; bars without trades are mid-quotes"},
    {"cohort": "Crypto spot hourly", "asset_class": "crypto", "frequency": "1h", "periods_per_year": 365 * 24,
     "n": CRYPTO_DAYS_2021_2023 * 24, "instruments": 24, "provider": "alpaca_crypto", "liquidity_class": "CRYPTO_MAJOR",
     "venue": "ALPACA_CRYPTO", "returns": True, "limits": "mid-quote bars in thin hours"},
    {"cohort": "Treasury par yields daily", "asset_class": "fixed_income", "frequency": "1d", "periods_per_year": 252,
     "n": 8500, "instruments": 1, "provider": "us_treasury", "returns": False,
     "limits": "yields, not returns; current revised values"},
    {"cohort": "Macro monthly (BLS, BEA)", "asset_class": "macroeconomics", "frequency": "1M", "periods_per_year": 12,
     "n": 408, "instruments": 21, "provider": "us_bls, us_bea", "returns": False,
     "limits": "current vintages, no release timestamps: diagnostic-only"},
    {"cohort": "Fama-French factors daily", "asset_class": "factors", "frequency": "1d", "periods_per_year": 252,
     "n": 25000, "instruments": 6, "provider": "french (licence conditional, deferred)", "returns": True,
     "limits": "regressors for factor alpha; revised history; deferred pending written permission"},
    {"cohort": "On-chain oracle rounds and DEX swaps", "asset_class": "onchain", "frequency": "event", "periods_per_year": None,
     "n": None, "instruments": 20, "provider": "faironchain", "returns": False,
     "limits": "oracle answers and swaps are not executable returns; 10 large files deferred by size cap"},
]

PLAN = {"alpha": 0.05, "power": (0.8, 0.9), "family_K": (1, 10, 50), "rho": (0.0, 0.1, 0.3),
        "strategy_vol_annual": 0.15, "round_trips_per_year": (12, 52, 252), "sufficient_sharpe": 1.0, "marginal_sharpe": 1.5}


def cohort_row(c: dict) -> dict:
    base = {k: c[k] for k in ("cohort", "asset_class", "frequency", "n", "instruments", "provider", "limits")}
    base.update(acquired_observations=0, status="blocked: not acquired (owner operator session pending)",
                statistical_status=STATISTICAL_STATUS)
    if not c["returns"] or c["n"] is None:
        return base | {"prospective_class": "diagnostic-only", "reason": "not a tradable return sample"}
    n, ppy = c["n"], c["periods_per_year"]
    grid = []
    for rho in PLAN["rho"]:
        ratio = lrv_ratio_ar1(rho)
        for K in PLAN["family_K"]:
            for pw in PLAN["power"]:
                a = PLAN["alpha"] / K  # Bonferroni planning level
                m = mde_standardized(n, lrv_ratio=ratio, alpha=a, power=pw)
                grid.append({"ar1": rho, "K": K, "power": pw, "n_eff": round(effective_n(n, ratio), 1),
                             "mde_sd": m, "mde_sharpe_annual": m * math.sqrt(ppy),
                             "mde_mean_return_annual": m * math.sqrt(ppy) * PLAN["strategy_vol_annual"]})
    sub = {"n": 1000, "mde_sharpe_annual": mde_sharpe_annual(1000, ppy, alpha=PLAN["alpha"] / 10)} if n >= 1000 else None
    ref = next(g for g in grid if g["ar1"] == 0.1 and g["K"] == 10 and g["power"] == 0.8)
    s = ref["mde_sharpe_annual"]
    klass = ("sufficient" if s <= PLAN["sufficient_sharpe"] else "marginal" if s <= PLAN["marginal_sharpe"] else "insufficient")
    econ = []
    if c.get("venue"):
        for rt in PLAN["round_trips_per_year"]:
            t = economics.Trade(c["venue"], c["liquidity_class"], 10_000.0, 100.0, 5e8 if c["asset_class"] != "crypto" else 1e8,
                                0.02 if c["asset_class"] != "crypto" else 0.04)
            be = {sc: economics.break_even(t, sc, rt)["break_even_annual_return"] for sc in economics.SCENARIOS}
            econ.append({"round_trips_per_year": rt, "break_even_annual_return": be,
                         "binding_constraint": ("statistical: MDE annual return exceeds base-cost break-even"
                                                if ref["mde_mean_return_annual"] > be["base"]
                                                else "economic: base-cost break-even exceeds MDE annual return")})
    return base | {"prospective_class": klass, "reference": "AR(1)=0.1, K=10 Bonferroni, power .8",
                   "reference_mde_sharpe_annual": s, "grid": grid, "d2_supported_window": sub,
                   "n_outside_d2_supported_sizes": n not in D2_SUPPORTED_N,
                   "years_for_sharpe_0_5": round(n_required(0.5 / math.sqrt(ppy), lrv_ratio=lrv_ratio_ar1(0.1),
                                                            alpha=0.005) / ppy, 1),
                   "economics_10k_usd_round_trip": econ,
                   "cross_section": {"K_eff_at_corr_0_3": round(effective_cross_section(c["instruments"], 0.3), 2),
                                     "K_eff_at_corr_0_6": round(effective_cross_section(c["instruments"], 0.6), 2)}}


def alpha_design() -> dict:
    """Hypothetical factor-alpha MDE (FF3-like daily factor Sharpes ~ 0.03, 0.01, 0.01 per day)."""
    out = {}
    for n in (1000, TRADING_DAYS_2016_2023):
        m = mde_alpha(n, sigma_resid=0.01, factor_sharpes=(0.03, 0.01, 0.01), lrv_ratio=lrv_ratio_ar1(0.1))
        out[str(n)] = {"mde_alpha_daily": m, "mde_alpha_annual": m * 252, "sigma_resid_daily": 0.01}
    return {"design": "HYPOTHETICAL: 3 factors, daily factor Sharpe (.03,.01,.01), residual sd 1%/day, AR(1)=.1, "
                      "one-sided .05, power .8; method EWC_T (development-supported, not qualified)", "mde": out}


def feasibility_matrix() -> dict:
    return {"version": 1, "statistical_status": STATISTICAL_STATUS, "plan": PLAN,
            "cohorts": [cohort_row(c) for c in COHORTS], "factor_alpha": alpha_design(),
            "classification_rule": "prospective_class from reference MDE annual Sharpe: <=1.0 sufficient, <=1.5 marginal, "
                                   "else insufficient; non-return series diagnostic-only. Never a finding of profitability."}
