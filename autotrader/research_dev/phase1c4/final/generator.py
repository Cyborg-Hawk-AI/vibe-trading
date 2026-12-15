"""Parent-side model constants for ``kernel.draw``, taken from the frozen 1C.3 code.

The kernel runs the frozen ``tf2ss`` recursion vectorized across rows. Its initial state is drawn
from the frozen stationary covariance (``confirmation_1c3.state_model``), so each row has the
law of ``confirmation_1c3.sample``. ``test_final`` checks paths against the frozen per-observation
loop (equal to 1e-12 given the same state and innovations; bitwise for ar_t9 and garch) and checks
stress draws against the development definitions ``dgp.draw``.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from scipy import linalg

from autotrader.research_dev.phase1c4.final import kernel
from autotrader.stats.confirmation_1c3 import LINEAR, state_model


@lru_cache(maxsize=None)
def params(case: str) -> dict:
    if case not in LINEAR:
        return {"kind": case}
    a, b, c, d, cov, marginal = state_model(case)
    k = a.shape[0]
    # PSD-safe square root (the iid case has a zero 1x1 covariance): factor @ factor.T == cov.
    w, u = linalg.eigh((cov + cov.T) / 2)
    chol = u * np.sqrt(np.clip(w, 0, None)) if k else np.zeros((0, 0))
    return {"kind": "linear", "k": k, "a": a, "b": b[:, 0], "c": c[0], "d": float(d), "chol": chol,
            "scale": float(np.sqrt(marginal)), "white": not (a.any() or b.any() or c.any())}


def draw(case: str, n: int, rows: int, rng: np.random.Generator) -> np.ndarray:
    return kernel.draw(case, n, rows, rng, params(case))
