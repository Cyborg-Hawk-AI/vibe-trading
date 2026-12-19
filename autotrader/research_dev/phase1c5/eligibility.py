"""D. Fail-closed real-data statistical eligibility screen for D2 (mean, Sharpe), with calibration.

Diagnostics cannot prove stationarity or finite moments. The screen refuses detectable
violations of D2's development-supported scope, and its own effect on inference is measured
(post-screen size among passing datasets). PREREGISTRATION.md section D.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy import stats

from autotrader.research_dev.phase1c4.final import kernel
from autotrader.research_dev.phase1c5 import common, prereg

SUPPORTED_N = (252, 504, 1000)
RHO_MAX = .75
LRV_RATIO_MAX = 8.0
STABILITY_LEVEL = .01
HILL_MIN = {"mean": 2.2, "sharpe": 3.5}
SCREEN_VERSION = "1C.5-eligibility.1"


def influence(x: np.ndarray, estimand: str) -> np.ndarray:
    return kernel.estimate_and_influence(np.asarray(x, dtype=float), estimand)[1]


def hill_index(x: np.ndarray) -> np.ndarray:
    """Hill tail index of |standardized x| from the k = ceil(sqrt n) largest values (rows)."""
    z = np.abs((x - x.mean(axis=-1, keepdims=True)) / x.std(axis=-1, keepdims=True))
    n = x.shape[-1]
    k = math.ceil(math.sqrt(n))
    top = -np.sort(-z, axis=-1)[..., :k + 1]
    with np.errstate(divide="ignore", invalid="ignore"):
        return 1.0 / np.mean(np.log(top[..., :k] / top[..., k:k + 1]), axis=-1)


def screen_statistics(x: np.ndarray, estimand: str) -> dict:
    """Vectorized screen statistics for rows of ``x`` (rows, n)."""
    n = x.shape[-1]
    psi = influence(x, estimand)
    var = (psi * psi).mean(axis=-1)
    with np.errstate(divide="ignore", invalid="ignore"):
        rho1 = (psi[..., 1:] * psi[..., :-1]).sum(axis=-1) / (n * var)
        ratio = common.bartlett_lrv(psi, math.ceil(math.sqrt(n))) / var
        h = n // 2
        nu_h = common.ewc_nu(h) if h >= 50 else None
        stab = common.ewc_lrv(psi[..., :h], nu_h) / common.ewc_lrv(psi[..., h:2 * h], nu_h)
    lo, hi = stats.f.ppf(STABILITY_LEVEL / 2, nu_h, nu_h), stats.f.isf(STABILITY_LEVEL / 2, nu_h, nu_h)
    hill = hill_index(x)
    return {"rho1": rho1, "lrv_ratio": ratio, "stability": stab, "stability_bounds": (float(lo), float(hi)),
            "hill": hill,
            "persistence_ok": (rho1 <= RHO_MAX) & (ratio <= LRV_RATIO_MAX),
            "stability_ok": (stab >= lo) & (stab <= hi),
            "tails_ok": hill >= HILL_MIN[estimand]}


def screen(values, timestamps, *, estimand: str, frequency: str, meaningful_effect: float | None = None) -> dict:
    """Fail-closed eligibility decision for one real return series. Never imputes."""
    reasons = []
    x = np.asarray(values, dtype=float)
    ts = pd.DatetimeIndex(timestamps)
    if estimand not in HILL_MIN:
        raise ValueError(f"Unsupported estimand {estimand!r}")
    if x.ndim != 1 or len(x) != len(ts):
        return {"eligible": False, "reasons": ["values and timestamps differ in length"], "version": SCREEN_VERSION}
    if ts.tz is None or ts.hasnans or not ts.is_unique or not ts.is_monotonic_increasing:
        reasons.append("timestamps must be timezone-aware, unique and strictly increasing")
    else:
        expected = pd.date_range(ts[0], ts[-1], freq=frequency)
        if len(expected) != len(ts) or not (expected == ts).all():
            reasons.append(f"timestamps are not the complete declared {frequency!r} grid (missing or irregular)")
    if not np.isfinite(x).all():
        reasons.append("missing or non-finite observations (no imputation)")
    if reasons:
        return {"eligible": False, "reasons": reasons, "version": SCREEN_VERSION}
    n = len(x)
    if n not in SUPPORTED_N:
        reasons.append(f"n={n} is outside the D2 development-supported sizes {SUPPORTED_N}: exploratory only")
    if np.var(x) <= 0:
        return {"eligible": False, "reasons": reasons + ["degenerate series"], "version": SCREEN_VERSION}
    s = screen_statistics(x[None], estimand)
    detail = {k: float(v[0]) for k, v in s.items() if k in ("rho1", "lrv_ratio", "stability", "hill")}
    if not s["persistence_ok"][0]:
        reasons.append(f"persistence: lag-1 autocorrelation {detail['rho1']:.3f} (max {RHO_MAX}) or LRV ratio "
                       f"{detail['lrv_ratio']:.2f} (max {LRV_RATIO_MAX})")
    if not s["stability_ok"][0]:
        reasons.append(f"long-run variance unstable across halves (ratio {detail['stability']:.2f})")
    if not s["tails_ok"][0]:
        reasons.append(f"tail index {detail['hill']:.2f} below {HILL_MIN[estimand]} for {estimand}")
    nu = common.ewc_nu(n) if n in SUPPORTED_N else None
    out = {"eligible": not reasons, "reasons": reasons, "statistics": detail, "version": SCREEN_VERSION, "n": n}
    if nu:
        psi = influence(x[None], estimand)
        se = math.sqrt(float(common.ewc_lrv(psi, nu)[0]) / n)
        mde = (stats.t.isf(.05, nu) + stats.t.isf(.20, nu)) * se
        out["minimum_detectable_effect_80pct"] = mde
        if meaningful_effect is not None:
            out["underpowered"] = bool(mde > meaningful_effect)
    return out


def eligibility_cell(case: str, n: int, estimand: str, N: int) -> dict:
    cases = prereg.ELIGIBILITY["in_scope"] + prereg.ELIGIBILITY["out_of_scope"]
    with common.Timer() as tm:
        g = common.rng("eligibility", cases.index(case), n, prereg.ELIGIBILITY["estimands"].index(estimand))
        nu = common.ewc_nu(n)
        c1, c2 = stats.t.isf(.05, nu), stats.t.isf(.025, nu)
        tot = {"pass": 0, "persistence_fail": 0, "stability_fail": 0, "tails_fail": 0,
               "rej_all": 0, "rej_pass": 0, "cov2_pass": 0, "cov2_all": 0}
        for start in range(0, N, 1000):
            x = common.draw(case, n, min(1000, N - start), g)
            s = screen_statistics(x, estimand)
            ok = s["persistence_ok"] & s["stability_ok"] & s["tails_ok"]
            _, _, est, se = common.d2_t(x, estimand)
            rej = est - c1 * se > 0
            cov2 = (est - c2 * se <= 0) & (0 <= est + c2 * se)
            tot["pass"] += int(ok.sum())
            tot["persistence_fail"] += int((~s["persistence_ok"]).sum())
            tot["stability_fail"] += int((~s["stability_ok"]).sum())
            tot["tails_fail"] += int((~s["tails_ok"]).sum())
            tot["rej_all"] += int(rej.sum())
            tot["rej_pass"] += int((rej & ok).sum())
            tot["cov2_pass"] += int((cov2 & ok).sum())
            tot["cov2_all"] += int(cov2.sum())
    passed = tot["pass"]
    return {"case": case, "n": n, "estimand": estimand, "N": N, "cpu": tm.seconds,
            "in_scope": case in prereg.ELIGIBILITY["in_scope"],
            "pass_rate": common.rate_summary(passed, N),
            "fail_rates": {k: tot[k] / N for k in ("persistence_fail", "stability_fail", "tails_fail")},
            "size_unscreened": common.rate_summary(tot["rej_all"], N),
            "cover2_unscreened": tot["cov2_all"] / N,
            "size_post_screen": common.rate_summary(tot["rej_pass"], passed) if passed else None,
            "cover2_post_screen": tot["cov2_pass"] / passed if passed else None}
