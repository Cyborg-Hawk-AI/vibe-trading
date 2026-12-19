"""Protocol 1C.3 studentized stationary bootstrap. Development evidence only."""

import math

import numpy as np

from autotrader.stats.inference import stationary_bootstrap_indices
from autotrader.stats.returns import StatisticalRefusal

RESAMPLES = 1999
SAMPLE_SIZES = (252, 504, 1000)
METHOD_VERSION = "1C.3"


def estimate_and_se(samples, estimand: str, lag: int):
    """Vectorized plug-in mean or Sharpe and its Bartlett standard error."""
    if estimand not in {"mean", "sharpe"}:
        raise ValueError("Unsupported studentized estimand")
    samples = np.asarray(samples, dtype=float)
    n = samples.shape[-1]
    mean = samples.mean(axis=-1)
    centered = samples - mean[..., None]
    variance = np.einsum("...i,...i->...", centered, centered) / n
    if not np.isfinite(variance).all() or np.any(variance <= 0):
        raise StatisticalRefusal("unavailable", "Degenerate bootstrap sample")
    if estimand == "sharpe":
        sigma = np.sqrt(variance)
        mean = mean / sigma
        z = centered / sigma[..., None]
        centered = z - mean[..., None] * (z**2 - 1) / 2
        centered -= centered.mean(axis=-1, keepdims=True)
        variance = np.einsum("...i,...i->...", centered, centered) / n
    for k in range(1, lag + 1):
        covariance = np.einsum("...i,...i->...", centered[..., k:], centered[..., :-k]) / n
        variance += 2 * (1 - k / (lag + 1)) * covariance
    if not np.isfinite(variance).all() or np.any(variance <= 0) or not np.isfinite(mean).all():
        raise StatisticalRefusal("unavailable", "Undefined studentizer")
    return mean, np.sqrt(variance / n)


def studentized_test(returns, estimand: str, null: float, *, seed: int) -> dict:
    """Locked 1C.3 test for finite real inputs at exact supported sample sizes.

    The caller must establish the stationary short-memory sampling assumptions.
    A single invalid draw refuses the entire evaluation.
    """
    x = np.asarray(returns, dtype=float)
    if x.ndim != 1 or len(x) not in SAMPLE_SIZES or not np.isfinite(x).all() or not math.isfinite(null):
        raise StatisticalRefusal("unavailable", "Unsupported sample or null")
    n = len(x)
    block = 2 * math.ceil(math.cbrt(n))
    lag = math.floor(math.sqrt(math.sqrt(n)))
    estimate, se = estimate_and_se(x, estimand, lag)
    rng = np.random.Generator(np.random.PCG64(seed))
    pivots = []
    for start in range(0, RESAMPLES, 128):
        idx = stationary_bootstrap_indices(n, min(128, RESAMPLES - start), block, rng)
        fitted, scale = estimate_and_se(x[idx], estimand, lag)
        pivots.append((fitted - estimate) / scale)
    pivot = np.sort(np.concatenate(pivots))
    observed = (estimate - null) / se
    if not np.isfinite(pivot).all() or not math.isfinite(observed):
        raise StatisticalRefusal("unavailable", "Undefined studentized pivot")
    one = (RESAMPLES + 1) // 20
    two = (RESAMPLES + 1) // 40
    lower, upper = estimate - pivot[-two] * se, estimate - pivot[two - 1] * se
    return {"method_version": METHOD_VERSION, "estimand": estimand, "n": n, "seed": seed,
            "estimate": float(estimate), "standard_error": float(se), "statistic": float(observed),
            "null": null, "bandwidth": lag, "mean_block": block, "resamples": RESAMPLES,
            "p_value": float((1 + np.count_nonzero(pivot >= observed)) / (RESAMPLES + 1)),
            "ci": (float(lower), float(upper)), "one_sided_lower": float(estimate - pivot[-one] * se),
            "evidence_class": "diagnostic_only"}
