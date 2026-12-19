"""A. Factor-adjusted alpha: batched OLS with five studentizers, synthetic calibration.

y_t = alpha + beta'F_t + e_t, with y net of the strategy's own costs and F tradable factor excess
returns over the same period. The influence of alpha-hat is IF_t = [Q^-1 X_t e_t]_0, which carries
loading uncertainty. See PREREGISTRATION.md section A.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4 import methods as dev_methods
from autotrader.research_dev.phase1c5 import common, prereg

CANDIDATES = tuple(prereg.ALPHA["candidates"])
BETA = np.array([1.0, 0.5, -0.3])
FACTOR_MEANS = np.array([0.03, 0.01, 0.01])
SIGMA_E = 0.5
COST_RATE = 0.02
COND_MAX = 1e8


class AlphaRefusal(ValueError):
    pass


def check_inputs(y, factors, y_times=None, f_times=None) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic refusals shared by every candidate (single series)."""
    y = np.asarray(y, dtype=float)
    f = np.asarray(factors, dtype=float)
    f = f[:, None] if f.ndim == 1 else f
    if (y_times is None) != (f_times is None):
        raise AlphaRefusal("Timestamps must be given for both strategy and factors, or for neither")
    if y_times is not None and (len(y_times) != len(f_times) or any(a != b for a, b in zip(y_times, f_times))):
        raise AlphaRefusal("Strategy and factor returns must share identical period timestamps")
    n, k = f.shape
    if y.ndim != 1 or len(y) != n:
        raise AlphaRefusal("Strategy and factor series lengths differ")
    if not (np.isfinite(y).all() and np.isfinite(f).all()):
        raise AlphaRefusal("Missing or non-finite observations: no imputation")
    if n < 10 * (k + 1):
        raise AlphaRefusal("Too few observations for the number of factors")
    x = np.column_stack([np.ones(n), f])
    if np.linalg.matrix_rank(x) < k + 1 or np.linalg.cond(x) > COND_MAX:
        raise AlphaRefusal("Rank-deficient or ill-conditioned factor design")
    return y, f


def batch_alpha(y: np.ndarray, f: np.ndarray) -> dict:
    """y (R, n), f (R, n, K). Returns candidate -> (est, se, c1, c2) arrays; NaN se = refusal."""
    R, n, K = f.shape
    x = np.concatenate([np.ones((R, n, 1)), f], axis=2)
    xtx = np.einsum("rti,rtj->rij", x, x)
    cond = np.linalg.cond(xtx)  # cond(X'X) = cond(X)^2
    bad = ~np.isfinite(cond) | (cond > COND_MAX**2)
    xtx[bad] = np.eye(K + 1)
    inv = np.linalg.inv(xtx)
    coef = np.einsum("rij,rtj,rt->ri", inv, x, y)
    e = y - np.einsum("rti,ri->rt", x, coef)
    alpha = coef[:, 0]
    infl = np.einsum("rt,rt->rt", np.einsum("rti,ri->rt", x, inv[:, 0, :] * n), e)
    infl = infl - infl.mean(axis=1, keepdims=True)
    out = {}
    z1, z2 = stats.norm.isf(.05), stats.norm.isf(.025)
    s2 = np.einsum("rt,rt->r", e, e) / (n - K - 1)
    dfo = n - K - 1
    out["OLS_IID"] = (alpha, np.sqrt(s2 * inv[:, 0, 0]), stats.t.isf(.05, dfo), stats.t.isf(.025, dfo))
    out["HC0_N"] = (alpha, np.sqrt(np.einsum("rt,rt->r", infl, infl) / n / n), z1, z2)
    out["NW_N"] = (alpha, np.sqrt(common.bartlett_lrv(infl, int(math.floor(n ** .25))) / n), z1, z2)
    fb = dev_methods.fixedb_table()["table"][str(n)]
    out["NW_FB"] = (alpha, np.sqrt(common.bartlett_lrv(infl, fb["lag"]) / n), fb["cv1"], fb["cv2"])
    nu = common.ewc_nu(n)
    out["EWC_T"] = (alpha, np.sqrt(common.ewc_lrv(infl, nu) / n), stats.t.isf(.05, nu), stats.t.isf(.025, nu))
    for name, (a, se, c1, c2) in out.items():
        se = np.where(bad | ~np.isfinite(se) | (se <= 0), np.nan, se)
        out[name] = (a, se, float(c1), float(c2))
    return out


def single_alpha(y, factors, rule="EWC_T", y_times=None, f_times=None) -> dict:
    y, f = check_inputs(y, factors, y_times, f_times)
    a, se, c1, c2 = batch_alpha(y[None], f[None])[rule]
    if not np.isfinite(se[0]):
        raise AlphaRefusal("Degenerate studentizer")
    a, se = float(a[0]), float(se[0])
    return {"alpha": a, "se": se, "ci": (a - c2 * se, a + c2 * se), "one_sided_lower": a - c1 * se, "rule": rule}


def simulate(resid: str, design: str, n: int, R: int, g: np.random.Generator, stress: str | None = None):
    mkt = common.draw("garch", n, R, g)
    z = g.standard_normal((R, n, 2))
    f2 = .3 * mkt + math.sqrt(1 - .09) * z[..., 0]
    if design == "collinear":
        f3 = .9 * f2 + math.sqrt(1 - .81) * z[..., 1]
    else:
        f3 = -.2 * mkt + math.sqrt(1 - .04) * z[..., 1]
    f = np.stack([mkt, f2, f3], axis=-1) + FACTOR_MEANS
    if resid == "iid":
        e = g.standard_normal((R, n))
    elif resid == "t3":
        e = g.standard_t(3, (R, n)) * math.sqrt(1 / 3)
    else:
        e = common.draw(resid, n, R, g)
    turnover = g.gamma(2.0, 0.5, (R, n)) * (0.5 + 0.5 * mkt**2)
    beta = np.broadcast_to(BETA, (R, n, 3)).copy()
    extra = 0.0
    if stress == "beta_break":
        beta[:, n // 2:, 0] = 1.5
    if stress == "omitted_factor":
        f4 = .5 * f2 + math.sqrt(.75) * g.standard_normal((R, n)) + .02
        extra = .5 * f4
    net = COST_RATE + np.einsum("rtk,rtk->rt", f, beta) + extra + SIGMA_E * e - COST_RATE * turnover
    return net, f


def flags(est, se, c1, c2, truth, null=0.0):
    refused = ~np.isfinite(se)
    with np.errstate(invalid="ignore"):
        lower1 = est - c1 * se
        rej = (lower1 > null) & ~refused
        cov2 = (est - c2 * se <= truth) & (truth <= est + c2 * se) & ~refused
        cov1 = (lower1 <= truth) & ~refused
    return rej, cov2, cov1, refused


def run_cell(resid: str, design: str, n: int, N: int, stress: str | None = None) -> dict:
    with common.Timer() as tm:
        key = (prereg.ALPHA["residuals"] + ["t3"]).index(resid), ["base", "collinear"].index(design), n, \
            [None, "omitted_factor", "beta_break", "t3_residuals"].index(stress)
        g = common.rng("alpha", *key)
        res = {c: [] for c in CANDIDATES}
        for start in range(0, N, 1000):
            y, f = simulate(resid, design, n, min(1000, N - start), g, stress)
            for c, v in batch_alpha(y, f).items():
                res[c].append(v)
        cell = {}
        for c in CANDIDATES:
            est = np.concatenate([v[0] for v in res[c]])
            se = np.concatenate([v[1] for v in res[c]])
            c1, c2 = res[c][0][2], res[c][0][3]
            by_effect = {}
            for eff in prereg.ALPHA["effects_resid_sd"]:
                a = eff * SIGMA_E
                rej, cov2, cov1, refused = flags(est + a, se, c1, c2, a)
                by_effect[str(eff)] = {"reject": common.rate_summary(int(rej.sum()), N),
                                       "cover2": common.rate_summary(int(cov2.sum()), N),
                                       "cover1": common.rate_summary(int(cov1.sum()), N),
                                       "refused": int(refused.sum())}
            cell[c] = {"effects": by_effect, "bias": float(np.nanmean(est)), "mean_width2": float(np.nanmean(2 * c2 * se))}
    return {"resid": resid, "design": design, "n": n, "N": N, "stress": stress, "candidates": cell, "cpu": tm.seconds}
