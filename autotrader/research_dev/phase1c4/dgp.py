"""Synthetic data-generating processes for 1C.4 development (vectorized over replications).

In-scope DGPs are the ten 1C.3 processes with identical parameters and unit marginal variance.
They are drawn vectorized for speed instead of through the frozen per-observation loop, so the
random streams differ from 1C.3 while the distributions are the same:

* Gaussian ARMA cases use ``lfilter`` with a 1,000-observation burn-in in place of the exact
  Lyapunov initialization. The slowest root modulus is .5 (AR(2) and ARMA(.5,-.4)), so the
  initial-state contribution is below .5**1000 (about 1e-301): numerically exact stationarity.
  Scaling uses the frozen analytical marginal variance (``confirmation_1c3.state_model``).
* ``ar_t9`` and ``garch`` follow the frozen recursions and burn-ins exactly.

Stress DGPs (OUT OF SCOPE; never qualification evidence) probe stronger dependence, skewness,
heavy tails and persistent volatility. Every process has mean zero and unit marginal variance,
so the true mean of ``x + s`` is ``s`` and its true Sharpe ratio is ``s``.

The generator never sees which candidate is evaluated; the DGP identity and true parameters
are used only to score outcomes (oracle diagnostics), never to choose a method per dataset.
"""

from __future__ import annotations

import numpy as np
from scipy import signal

from autotrader.stats.confirmation_1c3 import LINEAR, state_model  # frozen, read-only

IN_SCOPE = (*LINEAR, "ar_t9", "garch")
STRESS = {
    "ar_p60": "Gaussian AR(1) phi=.6 (stronger dependence)",
    "ar_p90": "Gaussian AR(1) phi=.9 (strong persistence, effective n ~ n/19)",
    "iid_chisq4": "IID standardized chi-square(4): skewness 1.41, excess kurtosis 3",
    "ar_chisq4": "AR(1) phi=.3 with standardized chi-square(4) innovations",
    "ar_t5": "AR(1) phi=.3, standardized t5 innovations (finite 4th, infinite 5th+ moments)",
    "iid_t3": "IID standardized t3 (infinite 4th moment: Sharpe influence variance infinite)",
    "garch_persist": "Gaussian GARCH(1,1) alpha=.08 beta=.90 (4th moment finite, 8th infinite)",
    "garch_igarch": "Gaussian GARCH(1,1) alpha=.05 beta=.94 (alpha+beta=.99)",
}
BURN = 1000


def _arma(phi, theta, eps):
    b = np.r_[1.0, theta]
    a = np.r_[1.0, -np.asarray(phi, dtype=float)]
    return signal.lfilter(b, a, eps, axis=-1)


def _garch(rng, reps, n, omega, alpha, beta, burn):
    z = rng.standard_normal((reps, n + burn))
    x = np.empty_like(z)
    v = np.ones(reps)
    for k in range(n + burn):
        x[:, k] = np.sqrt(v) * z[:, k]
        v = omega + alpha * x[:, k] ** 2 + beta * v
    return x[:, burn:]


def draw(case: str, n: int, reps: int, rng: np.random.Generator) -> np.ndarray:
    """``reps`` independent series of length ``n`` (shape (reps, n)), mean 0, variance 1."""
    if case in LINEAR:
        phi, theta = LINEAR[case]
        marginal = state_model(case)[5]
        return _arma(phi, theta, rng.standard_normal((reps, n + BURN)))[:, BURN:] / np.sqrt(marginal)
    if case == "ar_t9":   # frozen recursion: 256 burn-in, innovations scaled to unit marginal variance
        eps = rng.standard_t(9, (reps, n + 256)) * np.sqrt((7 / 9) * (1 - .3 ** 2))
        return _arma((.3,), (), eps)[:, 256:]
    if case == "garch":   # frozen recursion: .10 + .05 x^2 + .85 v, 2,000 burn-in from v = 1
        return _garch(rng, reps, n, .10, .05, .85, 2000)
    if case in ("ar_p60", "ar_p90"):
        phi = .6 if case == "ar_p60" else .9
        return _arma((phi,), (), rng.standard_normal((reps, n + 4 * BURN)) * np.sqrt(1 - phi ** 2))[:, 4 * BURN:]
    if case in ("iid_chisq4", "ar_chisq4"):
        e = (rng.chisquare(4, (reps, n + BURN)) - 4) / np.sqrt(8)
        if case == "iid_chisq4":
            return e[:, BURN:]
        return _arma((.3,), (), e * np.sqrt(1 - .09))[:, BURN:]
    if case == "ar_t5":
        return _arma((.3,), (), rng.standard_t(5, (reps, n + BURN)) * np.sqrt(3 / 5 * (1 - .09)))[:, BURN:]
    if case == "iid_t3":
        return rng.standard_t(3, (reps, n)) * np.sqrt(1 / 3)
    if case == "garch_persist":
        return _garch(rng, reps, n, .02, .08, .90, 4000)
    if case == "garch_igarch":
        return _garch(rng, reps, n, .01, .05, .94, 4000)
    raise ValueError(f"Unknown DGP {case!r}")


def true_lrv_mean(case: str, n: int) -> float:
    """V_n = gamma_0 + 2 sum (1 - k/n) gamma_k for the (unit-variance) in-scope Gaussian cases."""
    a, b, c, d, state_cov, marginal = state_model(case)
    direction = a @ state_cov @ c.T + b * d
    v = 1.0
    for k in range(1, n):
        v += 2 * (1 - k / n) * (c @ direction).item() / marginal
        direction = a @ direction
    return v
