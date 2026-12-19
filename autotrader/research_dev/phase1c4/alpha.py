"""E3: factor-adjusted alpha — specification, deterministic implementation and synthetic development.

Model (time-series regression on pre-registered tradable factors, contemporaneous timing):

    y_t = alpha + beta' f_t + e_t,     t = 1..n,

``y_t`` = strategy excess return **net of its own trading costs** on the scored grid; ``f_t`` =
K excess returns of tradable factor portfolios for the *same* period (both realized over
(t-1, t], so no factor value is known before the strategy return it explains). Estimand: alpha,
the mean net excess return not spanned by the factors.

Estimator: OLS with X_t = (1, f_t'). Writing Q = X'X/n and e_t the OLS residual, the influence
function of alpha-hat is ``IF_t = [Q^{-1} X_t e_t]_0`` (first row of the sandwich), which carries
the sampling uncertainty of the estimated loadings: alpha-hat = ybar - beta-hat' fbar, and
IF_t = e_t (1 - fbar' S_ff^{-1} (f_t - fbar)) to first order, with S_ff the factor covariance.
The standard error is sqrt(LRV(IF)/n) with residual dependence handled by the LRV rule:

* ``nw_fixedb``  Newey–West S = ceil(1.3 sqrt(n)), fixed-b critical values (table from stage 1),
* ``ewc``        EWC with nu = floor(0.4 n^(2/3)) projections, Student-t(nu) critical values,
* ``hac_normal`` reference only: Bartlett L = floor(n^(1/4)), normal critical values.

Refusals: misaligned or non-identical timestamps, non-finite values, rank-deficient or
ill-conditioned X (condition number > 1e8), n < 10 (K + 1), or a degenerate scale.

Trading costs: costs of the strategy reduce y; costs of replicating factor portfolios are not
subtracted from f (a benchmark-cost convention that must be pre-registered: gross factors
overstate the hurdle for cheap factors and understate it for expensive ones). Non-tradable
factors (macro surprises) are out of scope: their regression intercept is not an alpha.

Formal qualification requires a pre-registered factor model (identity, construction, data
vintage, cost convention) and a dedicated calibration matrix. This module is development only.
"""

from __future__ import annotations

import io
import json
import math
import time
from pathlib import Path

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4 import methods, registry
from autotrader.research_dev.phase1c4.dgp import _arma, _garch
from autotrader.research_dev.phase1c4.estimators import bartlett_lrv, ewc_lrv
from autotrader.research_dev.phase1c4.evidence import CpuLedger, atomic_write_bytes, atomic_write_json

RESULTS = Path(__file__).resolve().parent / "results"
BETA = np.array([1.0, 0.5, -0.3])
FACTOR_MEANS = np.array([0.03, 0.01, 0.01])
SIGMA_E = 0.5
COST_RATE = 0.02            # cost per unit turnover, in return units
RESIDUAL_CASES = ("iid", "ar_pos", "garch")
METHODS = ("nw_fixedb", "ewc", "hac_normal")


class AlphaRefusal(ValueError):
    pass


def factor_alpha(y, factors, y_times=None, f_times=None, rule="ewc") -> dict:
    """OLS alpha with a dependence-robust studentizer. Returns estimate, se, CI and one-sided bound."""
    y = np.asarray(y, dtype=float)
    f = np.asarray(factors, dtype=float)
    if f.ndim == 1:
        f = f[:, None]
    if y_times is not None or f_times is not None:
        if y_times is None or f_times is None or len(y_times) != len(f_times) or any(a != b for a, b in zip(y_times, f_times)):
            raise AlphaRefusal("Strategy and factor returns must share identical period timestamps")
    n, k = f.shape
    if y.ndim != 1 or len(y) != n or n < 10 * (k + 1) or not (np.isfinite(y).all() and np.isfinite(f).all()):
        raise AlphaRefusal("Unsupported sample")
    x = np.column_stack([np.ones(n), f])
    if np.linalg.cond(x) > 1e8:
        raise AlphaRefusal("Ill-conditioned factor design")
    q_inv = np.linalg.inv(x.T @ x / n)
    coef = q_inv @ (x.T @ y) / n
    e = y - x @ coef
    infl = (x @ q_inv[0]) * e
    infl = infl - infl.mean()
    if rule == "ewc":
        nu = methods.RULES["ewc_llsw"](n)
        lrv, q1, q2 = ewc_lrv(infl, nu), stats.t.isf(.05, nu), stats.t.isf(.025, nu)
    elif rule == "nw_fixedb":
        t = methods.fixedb_table()["table"].get(str(n))
        if t is None:
            raise AlphaRefusal("No fixed-b critical values for this n")
        lrv, q1, q2 = bartlett_lrv(infl, t["lag"]), t["cv1"], t["cv2"]
    elif rule == "hac_normal":
        lrv, q1, q2 = bartlett_lrv(infl, methods.RULES["lag_locked"](n)), stats.norm.isf(.05), stats.norm.isf(.025)
    else:
        raise ValueError(rule)
    if not (np.isfinite(lrv) and lrv > 0):
        raise AlphaRefusal("Degenerate studentizer")
    se = math.sqrt(lrv / n)
    a = float(coef[0])
    return {"alpha": a, "beta": coef[1:].tolist(), "se": se, "ci": (a - q2 * se, a + q2 * se),
            "one_sided_lower": a - q1 * se, "rule": rule, "q1": float(q1), "q2": float(q2)}


def simulate(case, n, reps, rng):
    """Factors (GARCH market + two correlated Gaussian factors), residuals, turnover-driven costs."""
    mkt = _garch(rng, reps, n, .10, .05, .85, 2000)
    z = rng.standard_normal((reps, n, 2))
    f2 = .3 * mkt + math.sqrt(1 - .09) * z[..., 0]
    f3 = -.2 * mkt + math.sqrt(1 - .04) * z[..., 1]
    f = np.stack([mkt, f2, f3], axis=-1) + FACTOR_MEANS
    if case == "iid":
        e = rng.standard_normal((reps, n))
    elif case == "ar_pos":
        e = _arma((.3,), (), rng.standard_normal((reps, n + 1000)) * math.sqrt(1 - .09))[:, 1000:]
    elif case == "garch":
        e = _garch(rng, reps, n, .10, .05, .85, 2000)
    else:
        raise ValueError(case)
    # Turnover rises with market variance (E[mkt^2] = 1 exactly for the unit-variance GARCH), so
    # E[turnover] = 1 and costs are heteroskedastic, volatility-linked and not linearly spanned
    # by the (symmetric) factors. Gross alpha is planted as the expected cost, so net alpha = 0.
    turnover = rng.gamma(2.0, 0.5, (reps, n)) * (0.5 + 0.5 * mkt ** 2)
    gross = COST_RATE * 1.0 + f @ BETA + SIGMA_E * e
    net = gross - COST_RATE * turnover
    return net, f                                                    # true net alpha = 0 by construction


def run(N=None, workers=None):
    t0 = time.process_time()
    N = N or registry.PLAN["alpha"]["N"]
    ledger = CpuLedger(RESULTS / "cpu_ledger.json", registry.BUDGET["cpu_seconds"], registry.BUDGET["stop_new_jobs_above_seconds"])
    ledger.admit(600.0)
    rows = {}
    for ci, case in enumerate(RESIDUAL_CASES):
        for n in registry.PLAN["alpha"]["n"]:
            rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([registry.DEV_SEED, registry.STAGE_CODES["alpha"], ci, n])))
            y, f = simulate(case, n, N, rng)
            out = np.full((len(METHODS), N, 5), np.nan)
            betas = np.full((N, 3), np.nan)
            for r in range(N):
                for mi, m in enumerate(METHODS):
                    try:
                        res = factor_alpha(y[r], f[r], rule=m)
                    except AlphaRefusal:
                        continue
                    out[mi, r] = [res["alpha"], res["se"], res["q1"], res["q2"], -res["q2"]]
                    betas[r] = res["beta"]
            rows[f"{case}|{n}"] = {"rows": out, "betas": betas}
    buf = io.BytesIO()
    np.savez_compressed(buf, **{f"{k}|{m}": v["rows"][i] for k, v in rows.items() for i, m in enumerate(METHODS)},
                        **{f"{k}|beta": v["betas"] for k, v in rows.items()})
    atomic_write_bytes(RESULTS / "raw" / "alpha" / "alpha_rows.npz", buf.getvalue())
    summary = summarize(rows)
    atomic_write_json(RESULTS / "alpha_summary.json", summary)
    ledger.record("alpha", time.process_time() - t0)
    return summary


def summarize(rows):
    resid_sd = SIGMA_E          # effects expressed in residual-sd units: alpha = effect * SIGMA_E
    out = {}
    for key, v in rows.items():
        case, n = key.split("|")
        for i, m in enumerate(METHODS):
            cell = {}
            for eff in registry.EFFECTS:
                a = eff * resid_sd
                r = v["rows"][i].copy()
                r[:, 0] += a                   # exact: alpha-hat shifts, residuals and se unchanged
                o = methods.outcomes(r, a, 0.0)
                N = len(r)
                cell[str(eff)] = {"reject": float(o["reject"].mean()), "cover2": float(o["cover2"].mean()),
                                  "cover1": float(o["cover1"].mean()), "refused": float(o["refused"].mean()),
                                  "width2": float(np.nanmean(o["width2"])), "N": N}
            cell["alpha_bias"] = float(np.nanmean(v["rows"][i][:, 0]))
            cell["alpha_bias_se"] = float(np.nanstd(v["rows"][i][:, 0]) / math.sqrt(len(v["rows"][i])))
            cell["beta_bias"] = (np.nanmean(v["betas"], axis=0) - BETA).round(5).tolist()
            out[f"{case}|{n}|{m}"] = cell
    return {"spec": {"beta": BETA.tolist(), "factor_means": FACTOR_MEANS.tolist(), "sigma_e": SIGMA_E,
                     "cost_rate": COST_RATE, "effects_in_residual_sd": list(registry.EFFECTS)}, "cells": out}


if __name__ == "__main__":
    s = run()
    for k, c in s["cells"].items():
        print(k, {e: (round(c[e]["reject"], 4), round(c[e]["cover2"], 4)) for e in ("0.0", "0.1")}, round(c["alpha_bias"], 5))
