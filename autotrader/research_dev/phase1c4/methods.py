"""Pre-registered Phase 1C.4 development candidates for mean and Sharpe inference.

Every candidate maps one data vector to ``(estimate, se, q1, qhi, qlo)``:

* two-sided 95% interval ``[estimate - qhi*se, estimate - qlo*se]``;
* one-sided 95% lower bound ``estimate - q1*se``;
* the one-sided test of ``H0: theta <= theta0`` rejects iff the lower bound is strictly above
  ``theta0``. For the bootstrap candidates this is the same event as the 1C.3 p-value rule
  ``(1 + #{pivot* >= t_obs})/2000 <= .05`` except on exact ties (probability zero).

Consequence used throughout: for the *true* null (effect 0, theta = theta0) one-sided
rejection is exactly the complement of one-sided coverage. Under an alternative
(theta = theta0 + effect) rejection concerns ``theta0`` while coverage concerns ``theta``, so the
two endpoints are different events and are not complements.

Rows of NaN are refusals (any degenerate or non-finite scale, estimate or pivot), matching
the 1C.3 rule that one invalid bootstrap draw refuses the whole replication.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4.estimators import (
    autocovariances, bartlett_lrv, block_sum_lrv, estimate_and_influence, ewc_lrv,
    mbb_population_weights, weighted_estimate,
)
from autotrader.stats.inference import stationary_bootstrap_indices  # frozen, read-only

RESAMPLES = 1999
BATCH = 128
ONE = (RESAMPLES + 1) // 20   # 100 -> 1,900th ascending pivot
TWO = (RESAMPLES + 1) // 40   # 50  -> 50th and 1,950th ascending pivots
HERE = Path(__file__).resolve().parent
FIXEDB_TABLE = HERE / "results" / "fixedb_critical_values.json"


def _cbrt_ceil(n):
    return math.ceil(math.cbrt(n))  # identical to the frozen 1C.3 rule


RULES = {
    "sb_long_block": lambda n: 2 * _cbrt_ceil(n),       # 14, 16, 20 (locked 1C.3)
    "sb_short_block": lambda n: _cbrt_ceil(n),          # 7, 8, 10
    "lag_locked": lambda n: math.floor(math.sqrt(math.sqrt(n))),  # 3, 4, 5
    "lag_double": lambda n: 2 * math.floor(math.sqrt(math.sqrt(n))),  # 6, 8, 10
    "nw_llsw": lambda n: math.ceil(1.3 * math.sqrt(n)),  # 21, 30, 42
    "ewc_llsw": lambda n: math.floor(0.4 * n ** (2 / 3) + 1e-9),  # 15, 25, 40 (guard: 0.4*1000^(2/3) = 39.999...)
    "mbb_block": lambda n: _cbrt_ceil(n),               # 7, 8, 10 (divide 252, 504, 1000)
}

# family -> (bootstrap kind, block rule, [(candidate, lag rule), ...])
BOOT_FAMILIES = {
    "sb_long": ("sb", "sb_long_block", [("A", "lag_locked"), ("C", "lag_double")]),
    "sb_short": ("sb", "sb_short_block", [("B", "lag_locked"), ("BC", "lag_double")]),
    "mbb": ("mbb", "mbb_block", [("F", None)]),
}

CANDIDATES = {
    "A": "Frozen 1C.3 baseline: studentized stationary bootstrap, mean block 2*ceil(n^(1/3)), Bartlett L=floor(n^(1/4))",
    "B": "Studentized stationary bootstrap, shorter mean block ceil(n^(1/3)), Bartlett L=floor(n^(1/4))",
    "C": "Studentized stationary bootstrap, block 2*ceil(n^(1/3)), doubled Bartlett L=2*floor(n^(1/4))",
    "BC": "Studentized stationary bootstrap, block ceil(n^(1/3)), Bartlett L=2*floor(n^(1/4))",
    "D1": "Newey–West t, S=ceil(1.3 n^(1/2)), fixed-b critical values (exact-n IID-Gaussian simulation)",
    "D2": "EWC t, nu=floor(0.4 n^(2/3)) cosine projections, Student-t(nu) critical values",
    "F": "Moving-block bootstrap-t, block ceil(n^(1/3)), matched (Götze–Künsch) studentizers: Bartlett L=b-1 "
         "in the data world, within-resample block-sum variance in the bootstrap world, centered at E*",
    "Z0": "Reference only: Bartlett L=floor(n^(1/4)) HAC t with normal critical values (no bootstrap)",
}


@lru_cache(maxsize=1)
def fixedb_table() -> dict:
    if not FIXEDB_TABLE.exists():
        raise FileNotFoundError("Run stage1 to derive the fixed-b critical value table")
    return json.loads(FIXEDB_TABLE.read_text())


def compute_fixedb_table(seed: int, draws: int = 400_000, chunk: int = 4_000) -> dict:
    """Exact-n critical values of the Bartlett(S) t statistic under IID Gaussian data.

    Under the fixed-b asymptotics of Kiefer and Vogelsang (2005) the t statistic converges to a
    nonstandard, b = S/n dependent law that does not depend on the DGP; simulating the exact-n
    statistic under IID Gaussian data gives that reference law including its finite-n part. The
    statistic is scale invariant, so N(0, 1) is without loss of generality. Symmetry is used:
    cv1 = 0.90 quantile of |t|, cv2 = 0.95 quantile of |t|.
    """
    table = {}
    for n in (252, 504, 1000):
        lag = RULES["nw_llsw"](n)
        rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([seed, n])))
        tabs = []
        for start in range(0, draws, chunk):
            x = rng.standard_normal((min(chunk, draws - start), n))
            _, u = estimate_and_influence(x, "mean")
            tabs.append(np.abs(np.sqrt(n) * x.mean(axis=1) / np.sqrt(bartlett_lrv(u, lag))))
        a = np.concatenate(tabs)
        cv1, cv2 = np.quantile(a, [0.90, 0.95])
        table[str(n)] = {"lag": lag, "b": lag / n, "cv1": float(cv1), "cv2": float(cv2), "draws": draws,
                         "normal_cv1": float(stats.norm.isf(.05)), "normal_cv2": float(stats.norm.isf(.025))}
    return {"seed": seed, "rule": "S=ceil(1.3 sqrt(n))", "table": table}


def _ewc_q(n):
    nu = RULES["ewc_llsw"](n)
    return nu, float(stats.t.isf(.05, nu)), float(stats.t.isf(.025, nu))


def _quantiles(pivots):
    """(q1, qhi, qlo) from an unsorted (..., RESAMPLES) array; NaN if any pivot is non-finite."""
    p = np.sort(pivots, axis=-1)
    out = np.stack([p[..., -ONE], p[..., -TWO], p[..., TWO - 1]], axis=-1)
    bad = ~np.isfinite(pivots).all(axis=-1)
    out[bad] = np.nan
    return out


def sb_indices(n, block, seed):
    """Stationary-bootstrap indices drawn exactly as the frozen 1C.3 test draws them."""
    rng = np.random.Generator(np.random.PCG64(seed))
    return np.concatenate([stationary_bootstrap_indices(n, min(BATCH, RESAMPLES - s), block, rng)
                           for s in range(0, RESAMPLES, BATCH)])


def mbb_indices(n, block, seed):
    rng = np.random.Generator(np.random.PCG64(seed))
    starts = rng.integers(0, n - block + 1, size=(RESAMPLES, n // block))
    return (starts[..., None] + np.arange(block)).reshape(RESAMPLES, n)


def _finite_rows(est, se):
    ok = np.isfinite(est) & np.isfinite(se) & (se > 0)
    return ok


def evaluate(x: np.ndarray, estimand: str, shifts, seeds: dict, include=None) -> dict:
    """Evaluate every candidate on ``x + s`` for each shift ``s``; bootstrap draws are shared.

    ``seeds`` maps bootstrap family name -> integer seed. Returns candidate -> (len(shifts), 5)
    array of (estimate, se, q1, qhi, qlo); NaN rows are refusals.
    """
    x = np.asarray(x, dtype=float)
    n = len(x)
    shifts = np.asarray(shifts, dtype=float)
    data = x[None, :] + shifts[:, None]                       # (S, n)
    include = set(CANDIDATES) if include is None else set(include)
    out = {}
    est, psi = estimate_and_influence(data, estimand)         # (S,), (S, n)
    lags_needed = {RULES[r](n) for r in ("lag_locked", "lag_double", "nw_llsw")} | {RULES["mbb_block"](n) - 1}
    gam = autocovariances(psi, max(lags_needed))

    def closed(name, lrv, q1, q2):
        se = np.sqrt(lrv / n)
        row = np.stack([est, se, np.full_like(est, q1), np.full_like(est, q2), np.full_like(est, -q2)], axis=-1)
        row[~_finite_rows(est, se)] = np.nan
        out[name] = row

    if "Z0" in include:
        closed("Z0", bartlett_lrv(psi, RULES["lag_locked"](n), gam), stats.norm.isf(.05), stats.norm.isf(.025))
    if "D1" in include:
        t = fixedb_table()["table"][str(n)]
        closed("D1", bartlett_lrv(psi, t["lag"], gam), t["cv1"], t["cv2"])
    if "D2" in include:
        nu, q1, q2 = _ewc_q(n)
        closed("D2", ewc_lrv(psi, nu), q1, q2)

    for family, (kind, block_rule, members) in BOOT_FAMILIES.items():
        members = [(c, r) for c, r in members if c in include]
        if not members:
            continue
        block = RULES[block_rule](n)
        idx = sb_indices(n, block, seeds[family]) if kind == "sb" else mbb_indices(n, block, seeds[family])
        resampled = x[idx]                                    # (B, n), shift added below
        if kind == "mbb":
            w = mbb_population_weights(n, block)
            centre = weighted_estimate(data, w, estimand)     # (S,)
        for s_i, shift in enumerate(shifts):
            b_est, b_psi = estimate_and_influence(resampled + shift, estimand)
            if kind == "sb":
                lags = {c: RULES[r](n) for c, r in members}
                b_gam = autocovariances(b_psi, max(lags.values()))
                for c, lag in lags.items():
                    se_obs = math.sqrt(bartlett_lrv(psi[s_i], lag, gam[s_i]) / n)
                    b_se = np.sqrt(bartlett_lrv(b_psi, lag, b_gam) / n)
                    with np.errstate(divide="ignore", invalid="ignore"):
                        piv = (b_est - est[s_i]) / np.where(b_se > 0, b_se, np.nan)
                    q = _quantiles(piv)
                    row = np.array([est[s_i], se_obs, *q])
                    if not (np.isfinite(row).all() and se_obs > 0):
                        row[:] = np.nan
                    out.setdefault(c, np.full((len(shifts), 5), np.nan))[s_i] = row
            else:
                lag = block - 1
                se_obs = math.sqrt(bartlett_lrv(psi[s_i], lag, gam[s_i]) / n)
                b_se = np.sqrt(block_sum_lrv(b_psi, block) / n)
                with np.errstate(divide="ignore", invalid="ignore"):
                    piv = (b_est - centre[s_i]) / np.where(b_se > 0, b_se, np.nan)
                q = _quantiles(piv)
                row = np.array([est[s_i], se_obs, *q])
                if not (np.isfinite(row).all() and se_obs > 0):
                    row[:] = np.nan
                out.setdefault("F", np.full((len(shifts), 5), np.nan))[s_i] = row
    return out


def outcomes(rows: np.ndarray, truth: float, null: float) -> dict:
    """Boolean endpoints from (..., 5) rows: reject H0 theta<=null, two/one-sided coverage of truth."""
    est, se, q1, qhi, qlo = np.moveaxis(rows, -1, 0)
    refused = ~np.isfinite(rows).all(axis=-1)
    lower1 = est - q1 * se
    lo2, hi2 = est - qhi * se, est - qlo * se
    with np.errstate(invalid="ignore"):
        return {"reject": (lower1 > null) & ~refused, "cover2": (lo2 <= truth) & (truth <= hi2) & ~refused,
                "cover1": (lower1 <= truth) & ~refused, "refused": refused, "width2": np.where(refused, np.nan, hi2 - lo2)}
