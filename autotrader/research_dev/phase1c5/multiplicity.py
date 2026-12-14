"""B. Multiple testing: D2 extreme-tail calibration, family simulations, matched-studentized MBB max-t.

Bonferroni, Holm, BH and BY are the frozen ``autotrader.stats.multiplicity`` implementations
applied to D2 one-sided p-values. MAXT_MBB is new (PREREGISTRATION.md section B).
"""

from __future__ import annotations

import math

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4.final import kernel
from autotrader.research_dev.phase1c5 import common, prereg
from autotrader.stats import multiplicity as frozen_mt

ALPHA = 0.05
B = 499


# ---------------------------------------------------------------- MAXT_MBB
def maxt_mbb(x: np.ndarray, g: np.random.Generator, alpha: float = ALPHA, resamples: int = B,
             delta: float = 0.0) -> dict:
    """Romano-Wolf step-down max-t for H0_k: mu_k <= delta, x of shape (n, K).

    Common moving-block starts across strategies; the statistic and every resample are studentized
    by the same functional (b x sample variance of the m block means), so the bootstrap pivot is
    matched to the data pivot.
    """
    x = np.asarray(x, dtype=float)
    if x.ndim != 2 or not np.isfinite(x).all():
        raise ValueError("finite (n, K) returns required")
    n, K = x.shape
    b = math.ceil(n ** (1 / 3))
    m = n // b
    L = m * b
    bm = x[:L].reshape(m, b, K).mean(axis=1)
    sig2 = b * bm.var(axis=0, ddof=1)
    if np.any(~np.isfinite(sig2) | (sig2 <= 0)):
        raise ValueError("degenerate block variance")
    t = math.sqrt(L) * (bm.mean(axis=0) - delta) / np.sqrt(sig2)
    cs = np.vstack([np.zeros((1, K)), np.cumsum(x, axis=0)])
    obm = (cs[b:] - cs[:-b]) / b                      # (n - b + 1, K) overlapping block means
    center = obm.mean(axis=0)
    starts = g.integers(0, n - b + 1, size=(resamples, m))
    # Selected-block sums as count-matrix products (identical statistic, BLAS instead of gathers).
    counts = np.zeros((resamples, n - b + 1))
    np.add.at(counts, (np.repeat(np.arange(resamples), m), starts.ravel()), 1.0)
    s1 = counts @ obm
    s2 = counts @ (obm * obm)
    v = b * np.maximum(s2 - s1 * s1 / m, 0.0) / (m - 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        tstar = math.sqrt(L) * (s1 / m - center) / np.sqrt(v)
    tstar = np.where(np.isfinite(tstar), tstar, np.inf)  # a degenerate resample can only make the test conservative
    reject = np.zeros(K, bool)
    while True:
        active = ~reject
        if not active.any():
            break
        crit = np.quantile(tstar[:, active].max(axis=1), 1 - alpha, method="higher")
        new = active & (t > crit)
        if not new.any():
            break
        reject |= new
    return {"t": t, "reject": reject, "block": b, "blocks": m}


# ---------------------------------------------------------------- B1 tail calibration
def tail_cell(case: str, N: int) -> dict:
    with common.Timer() as tm:
        n = prereg.TAIL["n"]
        g = common.rng("tail", common.IN_SCOPE_CASES.index(case))
        nu = common.ewc_nu(n)
        crit = {a: stats.t.isf(a, nu) for a in prereg.TAIL["levels"]}
        counts = {e: {a: 0 for a in crit} for e in prereg.TAIL["estimands"]}
        refused = {e: 0 for e in prereg.TAIL["estimands"]}
        for start in range(0, N, kernel.SUB_BATCH):
            x = common.draw(case, n, min(kernel.SUB_BATCH, N - start), g)
            for e in prereg.TAIL["estimands"]:
                t, *_ = common.d2_t(x, e)
                refused[e] += int((~np.isfinite(t)).sum())
                for a, c in crit.items():
                    counts[e][a] += int((t > c).sum())
    out = {"case": case, "n": n, "N": N, "cpu": tm.seconds, "estimands": {}}
    for e in prereg.TAIL["estimands"]:
        out["estimands"][e] = {"refused": refused[e], "levels": {
            str(a): {**common.rate_summary(k, N), "ratio_to_nominal": (k / N) / a,
                     "pass": bool(k / N <= 1.2 * a and common.cp_upper(k, N, .05) <= 2 * a)}
            for a, k in counts[e].items()}}
    return out


# ---------------------------------------------------------------- B2 families
def ar03(rows: int, n: int, g: np.random.Generator, burn: int = 200) -> np.ndarray:
    eps = g.standard_normal((rows, n + burn))
    eps *= math.sqrt(1 - .09)
    return kernel._ar1(eps, .3, burn)


def family_data(K: int, n: int, rho: float, n_alt: int, delta: float, g: np.random.Generator) -> np.ndarray:
    """(n, K) returns: one-factor equicorrelation rho, AR(.3) components, alternatives first."""
    z = ar03(K + 1, n, g)
    x = math.sqrt(rho) * z[0][None, :] + math.sqrt(1 - rho) * z[1:]
    x[:n_alt] += delta
    return x.T


def procedures(x: np.ndarray, g: np.random.Generator, with_maxt: bool) -> dict:
    p = common.d2_pvalue(x.T, "mean")
    out = {"BONF_D2": frozen_mt.bonferroni(p) <= ALPHA, "HOLM_D2": frozen_mt.holm(p) <= ALPHA,
           "BH_D2": frozen_mt.benjamini_hochberg(p, dependence="prds") <= ALPHA,
           "BY_D2": frozen_mt.benjamini_yekutieli(p) <= ALPHA}
    if with_maxt:
        out["MAXT_MBB"] = maxt_mbb(x, g)["reject"]
    return out


def family_cell(K: int, n: int, rho: float, pi1: float, N: int, with_maxt: bool = True) -> dict:
    with common.Timer() as tm:
        g = common.rng("family", K, n, int(rho * 10), int(pi1 * 10))
        n_alt = int(round(pi1 * K))
        acc = {}
        for _ in range(N):
            x = family_data(K, n, rho, n_alt, prereg.FAMILY["delta"], g)
            for name, rej in procedures(x, g, with_maxt).items():
                a = acc.setdefault(name, {"fwer": 0, "fdp": 0.0, "power": 0.0, "any": 0})
                v = int(rej[n_alt:].sum())
                r = int(rej.sum())
                a["fwer"] += v > 0
                a["fdp"] += v / max(r, 1)
                a["power"] += rej[:n_alt].mean() if n_alt else 0.0
                a["any"] += r > 0
    out = {"K": K, "n": n, "rho": rho, "pi1": pi1, "N": N, "cpu": tm.seconds, "procedures": {}}
    for name, a in acc.items():
        fwer = common.rate_summary(a["fwer"], N)
        fdr = a["fdp"] / N
        row = {"fwer": fwer, "fdr": fdr, "fdr_mc_se_upper": math.sqrt(max(fdr, 1e-12) / N),
               "power": a["power"] / N if n_alt else None, "any_rejection": a["any"] / N}
        if name in prereg.FAMILY["fwer_procedures"]:
            row["pass"] = bool(fwer["rate"] <= .05 + 2 * fwer["mc_se"] and fwer["cp95_upper"] <= .06)
        else:
            row["pass"] = bool(fdr <= .05 + 2 * row["fdr_mc_se_upper"])
        out["procedures"][name] = row
    return out
