"""Numpy-only computational kernel run inside worker processes (no scipy/pandas imports).

Workers import only this module and ``worker.py`` (about 26 MiB per process instead of about
166 MiB). Model constants (frozen state-space matrices, critical values) come from the parent
in ``params``, computed by ``generator.params`` and ``ewc.critical_values`` from the frozen code.

Data generation (equivalent in law to the frozen ``confirmation_1c3.sample``):
* Linear Gaussian cases run the frozen ``tf2ss`` state-space recursion itself, vectorized across
  rows: x_t = c s_t + d e_t, s_{t+1} = a s_t + b e_t. The initial state is drawn exactly from the
  frozen stationary law N(0, P) (P from the frozen Lyapunov solve) as chol(P) times a standard
  normal vector. Output is scaled by the frozen marginal standard deviation.
* ``ar_t9`` and ``garch`` use the frozen recursions with the same burn-ins and scalings.
* Stress cases reproduce the development definitions (``dgp.draw``) draw-for-draw.
"""

from __future__ import annotations

import numpy as np

BLOCK = 5_000          # replications per seed block and per checkpoint
SUB_BATCH = 1_000      # rows generated together inside a block (fixed: part of the seed schedule)
SEED_STAGE = 41        # distinguishes confirmation streams from every development stage code
REFUSED = 8


def block_rng(master: int, cell_index: int, block: int) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(
        [int(master), SEED_STAGE, int(cell_index), int(block)])))


# ---------------------------------------------------------------- recursions (vectorized over rows)
CHUNK = 256  # columns transposed at a time: contiguous inner loops, bounded extra memory


def _columns(arr):
    """Yield (start, contiguous (cols, rows) block) over column chunks of a (rows, T) array."""
    for start in range(0, arr.shape[1], CHUNK):
        yield start, np.ascontiguousarray(arr[:, start:start + CHUNK].T)


def _state_space(eps, s, a, b, c, d):
    """Frozen recursion x_t = c s_t + d e_t, s_{t+1} = a s_t + b e_t for k = 1 or 2 state dimensions,
    written with explicit coefficients in the frozen evaluation order."""
    k = s.shape[1]
    out = np.empty((eps.shape[1], eps.shape[0]))
    if k == 1:
        s0 = s[:, 0].copy()
        a00, b0, c0 = float(a[0, 0]), float(b[0]), float(c[0])
        for start, block in _columns(eps):
            for j, e in enumerate(block):
                out[start + j] = c0 * s0 + d * e
                s0 = a00 * s0 + b0 * e
    elif k == 2:
        s0, s1 = s[:, 0].copy(), s[:, 1].copy()
        (a00, a01), (a10, a11) = a.tolist()
        b0, b1 = (float(v) for v in b)
        c0, c1 = (float(v) for v in c)
        for start, block in _columns(eps):
            for j, e in enumerate(block):
                out[start + j] = (c0 * s0 + c1 * s1) + d * e
                s0, s1 = (a00 * s0 + a01 * s1) + b0 * e, (a10 * s0 + a11 * s1) + b1 * e
    else:
        raise ValueError("state dimension must be 1 or 2")
    return np.ascontiguousarray(out.T)


def _ar1(eps, phi, burn=0):
    """y_t = e_t + phi y_{t-1} from y_{-1} = 0 (lfilter([1], [1, -phi]) semantics); drop ``burn``."""
    out = np.empty((eps.shape[1] - burn, eps.shape[0]))
    prev = np.zeros(eps.shape[0])
    for start, block in _columns(eps):
        for j, e in enumerate(block):
            prev = e + phi * prev
            if start + j >= burn:
                out[start + j - burn] = prev
    return np.ascontiguousarray(out.T)


def _garch(z, burn, omega, alpha, beta):
    out = np.empty((z.shape[1] - burn, z.shape[0]))
    v = np.ones(z.shape[0])
    for start, block in _columns(z):
        for j, zk in enumerate(block):
            x = np.sqrt(v) * zk
            v = omega + alpha * x**2 + beta * v
            if start + j >= burn:
                out[start + j - burn] = x
    return np.ascontiguousarray(out.T)


def draw(case: str, n: int, rows: int, rng: np.random.Generator, params: dict) -> np.ndarray:
    kind = params["kind"]
    if kind == "linear":
        eps = rng.standard_normal((rows, n))
        if params["k"] == 0:
            return eps / params["scale"]
        s0 = rng.standard_normal((rows, params["k"])) @ params["chol"].T
        if params["white"]:  # iid: a = b = c = 0, so c s + d e == d e exactly (up to the sign of zero)
            return (params["d"] * eps) / params["scale"]
        return _state_space(eps, s0, params["a"], params["b"], params["c"], params["d"]) / params["scale"]
    if case == "ar_t9":
        eps = rng.standard_t(9, (rows, n + 256))
        eps *= np.sqrt((7 / 9) * (1 - .3**2))
        return _ar1(eps, .3, 256)
    if case == "garch":
        return _garch(rng.standard_normal((rows, n + 2000)), 2000, .10, .05, .85)
    burn = 1000
    if case in ("ar_p60", "ar_p90"):
        phi = .6 if case == "ar_p60" else .9
        eps = rng.standard_normal((rows, n + 4 * burn))
        eps *= np.sqrt(1 - phi**2)
        return _ar1(eps, phi, 4 * burn)
    if case == "ar_t5":
        eps = rng.standard_t(5, (rows, n + burn))
        eps *= np.sqrt(3 / 5 * (1 - .09))
        return _ar1(eps, .3, burn)
    if case == "iid_t3":
        return rng.standard_t(3, (rows, n)) * np.sqrt(1 / 3)
    if case == "garch_persist":
        return _garch(rng.standard_normal((rows, n + 4000)), 4000, .02, .08, .90)
    raise ValueError(f"Unknown case {case!r}")


# ---------------------------------------------------------------- EWC (D2)
_BASIS = {}


def cosine_basis(n: int, nu: int) -> np.ndarray:
    key = (n, nu)
    if key not in _BASIS:
        t = np.arange(1, n + 1)[:, None] - 0.5
        j = np.arange(1, nu + 1)[None, :]
        basis = np.sqrt(2.0 / n) * np.cos(np.pi * j * t / n)
        basis.setflags(write=False)
        _BASIS[key] = basis
    return _BASIS[key]


def estimate_and_influence(x: np.ndarray, estimand: str):
    mean = x.mean(axis=-1)
    centered = x - mean[..., None]
    if estimand == "mean":
        return mean, centered
    if estimand != "sharpe":
        raise ValueError(f"Unsupported estimand {estimand!r}")
    var = np.einsum("...i,...i->...", centered, centered) / x.shape[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        sd = np.sqrt(np.where(var > 0, var, np.nan))
        sharpe = mean / sd
        z = centered / sd[..., None]
        psi = z - sharpe[..., None] * (z * z - 1.0) / 2.0
    psi = psi - psi.mean(axis=-1, keepdims=True)
    return sharpe, psi


def inference(x: np.ndarray, estimand: str, nu: int):
    """(estimate, se) per row; both NaN for a refusal."""
    n = x.shape[-1]
    est, psi = estimate_and_influence(x, estimand)
    lam = psi @ cosine_basis(n, nu)
    lrv = (lam * lam).mean(axis=-1)
    with np.errstate(invalid="ignore"):
        se = np.sqrt(lrv / n)
    ok = np.isfinite(est) & np.isfinite(se) & (se > 0) & np.isfinite(x).all(axis=-1)
    return np.where(ok, est, np.nan), np.where(ok, se, np.nan)


def trial_flags(x: np.ndarray, estimand: str, null: float, truth: float, nu: int, c1: float, c2: float) -> np.ndarray:
    """bit0 reject H0: theta <= null; bit1 two-sided coverage of truth; bit2 one-sided coverage;
    exactly 8 for a refusal."""
    est, se = inference(x, estimand, nu)
    refused = ~np.isfinite(se)
    with np.errstate(invalid="ignore"):
        lower1 = est - c1 * se
        lo2, hi2 = est - c2 * se, est + c2 * se
        flags = ((lower1 > null).astype(np.uint8)
                 | (((lo2 <= truth) & (truth <= hi2)).astype(np.uint8) << 1)
                 | ((lower1 <= truth).astype(np.uint8) << 2))
    flags[refused] = REFUSED
    return flags
