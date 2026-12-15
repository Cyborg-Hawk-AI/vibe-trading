"""Point estimators, influence functions and long-run-variance (LRV) estimators.

Conventions (prospective for 1C.4; the frozen 1C.3/1C.2 modules are not changed):

* Mean: plug-in sample mean; influence ``x_t - mean``.
* Sharpe: plug-in ``mean / sd`` with the **population divisor** (``ddof=0``), matching the
  locked 1C.3 influence function. ``autotrader.stats.protocol`` (1C.2, frozen) still describes
  ``ddof=1``; 1C.4 resolves the inconsistency prospectively by stating ``ddof=0`` for every
  inferential Sharpe estimate and reporting the factor ``sqrt((n-1)/n)`` between the two.
  Influence (delta method, any finite fourth moment): with ``z = (x - mean)/sd`` and
  ``SR = mean/sd``, ``IF = z - SR (z^2 - 1)/2``. Derivation: IF(mean) = x - mu,
  IF(sd) = ((x - mu)^2 - sd^2)/(2 sd); IF(mu/sd) = IF(mu)/sd - mu IF(sd)/sd^2.
* Autocovariances use centered series and the 1/n divisor.

All functions are vectorized over leading axes (time is the last axis). Invalid outputs are
returned as NaN and handled by callers as refusals; nothing here raises on data values.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np


def estimate_and_influence(x: np.ndarray, estimand: str):
    """Return (estimate[...], influence[..., n]) with the influence centered to mean zero."""
    x = np.asarray(x, dtype=float)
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


def autocovariances(u: np.ndarray, max_lag: int) -> np.ndarray:
    """gamma_k = (1/n) sum_t u_t u_{t-k}, k = 0..max_lag, for already-centered ``u``."""
    n = u.shape[-1]
    out = np.empty(u.shape[:-1] + (max_lag + 1,))
    out[..., 0] = np.einsum("...i,...i->...", u, u) / n
    for k in range(1, max_lag + 1):
        out[..., k] = np.einsum("...i,...i->...", u[..., k:], u[..., :-k]) / n
    return out


def bartlett_weights(lag: int) -> np.ndarray:
    """Bartlett weights 1 - k/(lag+1), k = 0..lag (lag = number of included autocovariances)."""
    return 1.0 - np.arange(lag + 1) / (lag + 1.0)


def bartlett_lrv(u: np.ndarray, lag: int, gammas: np.ndarray | None = None) -> np.ndarray:
    """Newey–West/Bartlett LRV with lag truncation ``lag`` (identical to the 1C.3 convention).

    Accumulates in the frozen 1C.3 order, ``v += 2 * (1 - k/(lag+1)) * gamma_k``, so results are
    bitwise identical to ``autotrader.stats.studentized.estimate_and_se``.
    """
    g = autocovariances(u, lag) if gammas is None else gammas
    v = g[..., 0].copy()
    for k in range(1, lag + 1):
        v += 2 * (1 - k / (lag + 1)) * g[..., k]
    return v


@lru_cache(maxsize=None)
def cosine_basis(n: int, nu: int) -> np.ndarray:
    """EWC basis sqrt(2/n) cos(pi j (t - 1/2)/n), t = 1..n, j = 1..nu, shape (n, nu).

    The columns are orthonormal and orthogonal to the constant for nu < n, so under IID
    Gaussian data the projections are IID N(0, sigma^2) and independent of the mean.
    """
    t = np.arange(1, n + 1)[:, None] - 0.5
    j = np.arange(1, nu + 1)[None, :]
    basis = np.sqrt(2.0 / n) * np.cos(np.pi * j * t / n)
    basis.setflags(write=False)
    return basis


def ewc_lrv(u: np.ndarray, nu: int) -> np.ndarray:
    """Equal-weighted cosine LRV: mean over j of Lambda_j^2 (invariant to centering)."""
    lam = u @ cosine_basis(u.shape[-1], nu)
    return (lam * lam).mean(axis=-1)


def block_sum_lrv(u: np.ndarray, block: int) -> np.ndarray:
    """Within-resample block-sum LRV for a moving-block resample of k*block points.

    ``u`` must be the resampled influence series in block order, centered by its own mean.
    Estimates the bootstrap-world LRV consistently because resampled blocks are conditionally
    independent (the Götze–Künsch matched studentizer for the moving block bootstrap).
    """
    n = u.shape[-1]
    if n % block:
        raise ValueError("Resample length must be a multiple of the block length")
    sums = u.reshape(u.shape[:-1] + (n // block, block)).sum(axis=-1)
    return (sums * sums).sum(axis=-1) / n


def mbb_population_weights(n: int, block: int) -> np.ndarray:
    """Probability that a moving-block-bootstrap draw lands on each observation (edge effect)."""
    starts = n - block + 1
    cover = np.minimum.reduce([np.arange(1, n + 1), np.full(n, block), np.arange(n, 0, -1), np.full(n, starts)])
    return cover / (starts * block)


def weighted_estimate(x: np.ndarray, weights: np.ndarray, estimand: str) -> np.ndarray:
    """Estimand evaluated at the bootstrap population distribution sum_t w_t delta_{x_t}."""
    mu = x @ weights
    if estimand == "mean":
        return mu
    var = ((x - mu[..., None]) ** 2) @ weights
    with np.errstate(divide="ignore", invalid="ignore"):
        return mu / np.sqrt(np.where(var > 0, var, np.nan))
