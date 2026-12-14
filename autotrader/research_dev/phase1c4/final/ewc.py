"""D2: equal-weighted cosine (EWC) t inference for the mean and the Sharpe ratio (frozen copy).

Reproduces development candidate D2 (``methods.evaluate`` with include={"D2"}) exactly; see
``tests/test_final.py::test_d2_matches_development``. The computation lives in ``kernel.py``,
which workers import without scipy. Conventions:
* population divisor (ddof = 0);
* nu = floor(0.4 n^(2/3)) in exact integer arithmetic;
* Student-t(nu) critical values;
* reject H0: theta <= null iff the one-sided 95% lower bound exceeds null.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4.final import kernel

SUPPORTED_N = (252, 504, 1000)


def degrees_of_freedom(n: int) -> int:
    """Largest integer nu with nu <= 0.4 n^(2/3), i.e. 1000 nu^3 <= 64 n^2 (no floating point)."""
    nu = int(round(0.4 * n ** (2 / 3))) + 2
    while 1000 * nu ** 3 > 64 * n * n:
        nu -= 1
    return nu


@lru_cache(maxsize=None)
def critical_values(n: int) -> tuple[int, float, float]:
    if n not in SUPPORTED_N:
        raise ValueError(f"Unsupported sample size {n}")
    nu = degrees_of_freedom(n)
    return nu, float(stats.t.isf(.05, nu)), float(stats.t.isf(.025, nu))


def inference(x: np.ndarray, estimand: str):
    x = np.asarray(x, dtype=float)
    nu, c1, c2 = critical_values(x.shape[-1])
    est, se = kernel.inference(x, estimand, nu)
    return est, se, c1, c2


def trial_flags(x: np.ndarray, estimand: str, null: float, truth: float) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    return kernel.trial_flags(x, estimand, null, truth, *critical_values(x.shape[-1]))
