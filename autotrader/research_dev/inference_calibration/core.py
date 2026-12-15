"""Data-generating processes and estimators for IC-1 (vectorised over replications)."""
from __future__ import annotations

import math

import numpy as np
from scipy import signal, stats

from autotrader.research_dev.phase1c5 import common

BURN = 400
# gated estimators refuse when the lag-1 autocorrelation of the influence series exceeds the limit
ESTIMATOR_GATES = {"EWC_T|rho<=.5": ("EWC_T", .5), "EWC_T|rho<=.7": ("EWC_T", .7), "PW_NW|rho<=.7": ("PW_NW", .7),
                   "EWC_Q12|rho<=.7": ("EWC_Q12", .7)}


def _ar(g, rho, R, n):
    z = g.normal(size=(R, n + BURN))
    return signal.lfilter([math.sqrt(1 - rho * rho)], [1, -rho], z, axis=1)[:, BURN:]


def _garch(g, R, n, df=None):
    m = n + BURN
    z = g.standard_t(df, (R, m)) / math.sqrt(df / (df - 2)) if df else g.normal(size=(R, m))
    v, out = np.ones(R), np.empty((R, m))
    for i in range(m):
        out[:, i] = np.sqrt(v) * z[:, i]
        v = .04 + .10 * out[:, i] ** 2 + .86 * v
    return out[:, BURN:]


def sample(dgp: str, n: int, R: int, g: np.random.Generator):
    """Returns (y, f): strategy and benchmark returns (R, n) with true alpha 0 and beta 1."""
    f = g.normal(size=(R, n)) + .04
    if dgp == "iid":
        e = g.normal(size=(R, n))
    elif dgp.startswith("ar"):
        e = _ar(g, float(dgp[2:]), R, n)
    elif dgp == "garch":
        e = _garch(g, R, n)
    elif dgp == "garch_t5":
        e = _garch(g, R, n, df=5)
    elif dgp == "t3":
        e = g.standard_t(3, (R, n)) / math.sqrt(3)
    elif dgp.startswith("overlap"):
        h = int(dgp[7:])
        ze, zf = g.normal(size=(R, n + h - 1)), g.normal(size=(R, n + h - 1)) + .04
        k = np.ones(h) / math.sqrt(h)
        e = np.apply_along_axis(lambda r: np.convolve(r, k, "valid"), 1, ze)
        f = np.apply_along_axis(lambda r: np.convolve(r, k, "valid"), 1, zf)
    elif dgp == "stale30":
        e = g.normal(size=(R, n))
        y_true = f + e
        seen = g.random((R, n)) < .7
        seen[:, -1] = True
        acc, y = np.zeros(R), np.zeros((R, n))
        for t in range(n):
            acc += y_true[:, t]
            y[:, t] = np.where(seen[:, t], acc, 0.0)
            acc = np.where(seen[:, t], 0.0, acc)
        return y, f
    elif dgp == "irregular":
        k = g.integers(1, 4, size=(R, n))
        m = int(k.sum(1).max())
        de, df_ = g.normal(size=(R, m)), g.normal(size=(R, m)) + .04
        idx = np.cumsum(k, 1)
        ce = np.concatenate([np.zeros((R, 1)), np.cumsum(de, 1)], 1)
        cf = np.concatenate([np.zeros((R, 1)), np.cumsum(df_, 1)], 1)
        rows = np.arange(R)[:, None]
        e = np.diff(np.concatenate([np.zeros((R, 1)), ce[rows, idx]], 1), axis=1)
        f = np.diff(np.concatenate([np.zeros((R, 1)), cf[rows, idx]], 1), axis=1)
    elif dgp == "variance_break":
        e = g.normal(size=(R, n))
        e[:, : n // 2] *= .4
        e[:, n // 2:] *= 1.6
    elif dgp == "regime_vol":
        s = np.empty((R, n), bool)
        s[:, 0] = g.random(R) < .5
        u = g.random((R, n))
        for t in range(1, n):
            s[:, t] = np.where(u[:, t] < .98, s[:, t - 1], ~s[:, t - 1])
        e = g.normal(size=(R, n)) * np.where(s, 2.0, .5)
    elif dgp == "beta_break":
        e = g.normal(size=(R, n))
        y = f + e
        y[:, : n // 2] -= f[:, : n // 2] - .04
        y[:, n // 2:] += f[:, n // 2:] - .04
        return y, f
    else:
        raise ValueError(dgp)
    return f + e, f


def alpha_influence(y, f):
    """OLS intercept and its influence series (rows), as phase1c5.alpha.batch_alpha builds it."""
    R, n = y.shape
    x = np.stack([np.ones((R, n)), f], axis=2)
    xtx = np.einsum("rti,rtj->rij", x, x)
    inv = np.linalg.inv(xtx)
    coef = np.einsum("rij,rtj,rt->ri", inv, x, y)
    e = y - np.einsum("rti,ri->rt", x, coef)
    infl = np.einsum("rti,ri->rt", x, inv[:, 0, :] * n) * e
    s2 = (e * e).sum(1) / (n - 2)
    return coef[:, 0], infl - infl.mean(1, keepdims=True), np.sqrt(s2 * inv[:, 0, 0])


def autocov(u):
    n = u.shape[1]
    F = np.fft.rfft(u, 2 * n, axis=1)
    return np.fft.irfft(F * np.conj(F), axis=1)[:, :n] / n


def _bartlett(acov, lag):
    k = np.arange(acov.shape[1])
    w = np.clip(1 - k[None, :] / (lag[:, None] + 1.0), 0, None)
    w[:, 0] = .5
    return 2 * (w * acov).sum(1)


def rho1(acov):
    return np.where(acov[:, 0] > 0, acov[:, 1] / acov[:, 0], 0.0)


def andrews_lag(rho, n):
    r = np.clip(rho, -.97, .97)
    a1 = 4 * r * r / ((1 - r) ** 2 * (1 + r) ** 2)
    return np.minimum(np.floor(1.1447 * (a1 * n) ** (1 / 3)), n - 1)


def estimators(est, u, se_iid, g, boot):
    """Returns name -> (estimate, scale, crit_one_sided, crit_two_sided, refused) with t = est/scale."""
    R, n = u.shape
    z1, z2 = stats.norm.isf(.05), stats.norm.isf(.025)
    ac = autocov(u)
    rho = rho1(ac)
    out = {"OLS_IID": (se_iid, stats.t.isf(.05, n - 2), stats.t.isf(.025, n - 2))}
    out["NW_N"] = (np.sqrt(_bartlett(ac, np.full(R, math.floor(n ** .25))) / n), z1, z2)
    out["NW_A"] = (np.sqrt(np.maximum(_bartlett(ac, andrews_lag(rho, n)), 0) / n), z1, z2)
    rc = np.clip(rho, -.97, .97)
    v = u[:, 1:] - rc[:, None] * u[:, :-1]
    acv = autocov(v - v.mean(1, keepdims=True))
    lrv_v = np.maximum(_bartlett(acv, andrews_lag(rho1(acv), n - 1)), 0)
    out["PW_NW"] = (np.sqrt(lrv_v / (1 - rc) ** 2 / n), z1, z2)
    nu = common.ewc_nu(n)
    out["EWC_T"] = (np.sqrt(common.ewc_lrv(u, nu) / n), stats.t.isf(.05, nu), stats.t.isf(.025, nu))
    out["EWC_Q12"] = (np.sqrt(common.ewc_lrv(u, 12) / n), stats.t.isf(.05, 12), stats.t.isf(.025, 12))
    res = {k: (est, s, c1, c2, np.zeros(R, bool)) for k, (s, c1, c2) in out.items()}
    # circular block bootstrap of the mean (block length from the AR(1) rule for the mean), percentile
    rp = np.clip(rho, 0, .97)
    b = np.clip(np.ceil((2 * rp / (1 - rp * rp)) ** (2 / 3) * n ** (1 / 3)), 1, n // 4).astype(int)
    q1, q2 = np.empty(R), np.empty(R)
    for r in range(R):
        nb = -(-n // b[r])
        starts = g.integers(0, n, size=(boot, nb))
        idx = (starts[:, :, None] + np.arange(b[r])[None, None, :]).reshape(boot, -1)[:, :n] % n
        m = u[r][idx].mean(1)
        q1[r], q2[r] = np.quantile(m, .95), np.quantile(np.abs(m), .95)
    res["CBB"] = (est, np.ones(R), q1, q2, np.zeros(R, bool))
    # subsampling of sqrt(b) x block mean, b = ceil(n^(2/3))
    bs = math.ceil(n ** (2 / 3))
    c = np.concatenate([np.zeros((R, 1)), np.cumsum(u, 1)], 1)
    sm = (c[:, bs:] - c[:, :-bs]) / bs
    d = math.sqrt(bs) * sm
    res["SUBSAMPLE"] = (math.sqrt(n) * est, np.ones(R), np.quantile(d, .95, axis=1), np.quantile(np.abs(d), .95, axis=1),
                        np.zeros(R, bool))
    for name in [k for k in ESTIMATOR_GATES]:
        base, lim = ESTIMATOR_GATES[name]
        e_, s, c1, c2, _ = res[base]
        res[name] = (e_, s, c1, c2, rho > lim)
    return res, rho


def cp(k, n, level=.99):
    a = 1 - level
    lo = stats.beta.ppf(a / 2, k, n - k + 1) if k > 0 else 0.0
    hi = stats.beta.ppf(1 - a / 2, k + 1, n - k) if k < n else 1.0
    return float(lo), float(hi)


def verdict(size_k, cover_k, used, refused, total, windows):
    if refused > total / 2:
        return "refused_majority"
    if used == 0:
        return "refused_majority"
    s, c = cp(size_k, used), cp(cover_k, used)
    if s[0] > windows["size"][1] or c[1] < windows["coverage"][0]:
        return "invalid"
    s_ok = s[1] >= windows["size"][0] and s[0] <= windows["size"][1]
    c_ok = c[1] >= windows["coverage"][0] and c[0] <= windows["coverage"][1]
    if s_ok and c_ok:
        return "calibrated"
    return "conservative"
