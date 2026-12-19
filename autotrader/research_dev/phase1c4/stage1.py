"""Stage 1: deterministic derivations and analytic/diagnostic comparisons (no candidate scoring).

1. Fixed-b critical values for candidate D1 (exact-n IID-Gaussian simulation; seeded).
2. Studentizer consistency for the mean (review Stage 0): for each in-scope DGP compare
   * the data-world Bartlett LRV with the true V_n (HAC bias),
   * the stationary-bootstrap world variance Var*(sqrt(n) mean*) (Politis–Romano closed form,
     verified numerically in the tests) with V_n, and
   * the bootstrap-world expectation of the Bartlett studentizer E*[LRV_L(x*)] with Var*,
   giving the mismatch ratio that makes the 1C.3 bootstrap-t miscalibrated even for IID data.
   The same ratios are reported for the matched MBB studentizer (candidate F).
"""

from __future__ import annotations

import math
import time

import numpy as np

from autotrader.research_dev.phase1c4 import methods, registry
from autotrader.research_dev.phase1c4.dgp import IN_SCOPE, draw, true_lrv_mean
from autotrader.research_dev.phase1c4.estimators import autocovariances, bartlett_lrv, block_sum_lrv
from autotrader.research_dev.phase1c4.evidence import CpuLedger, atomic_write_json

DATASETS = 300
INNER = 199


def sb_variance(x: np.ndarray, block: float) -> float:
    """Var*(sqrt(n) mean*) for the circular stationary bootstrap (restart probability 1/block).

    Derivation: positions t and t+h lie in the same geometric block with probability q^h
    (q = 1 - p); given that, the pair is (X_j, X_{j+h mod n}) with j uniform, so
    Cov*(X*_t, X*_{t+h}) = q^h c(h) with c the circular autocovariance; otherwise the pair is
    independent given the data. Summing, Var*(sqrt(n) mean*) = c(0) + 2 sum_h (1 - h/n) q^h c(h).
    Writing c(h) = C(h) + C(n-h) with ordinary (non-circular) autocovariances C gives the
    Politis–Romano (1994) form C(0) + 2 sum_i [(1 - i/n) q^i + (i/n) q^(n-i)] C(i).
    """
    n = len(x)
    u = x - x.mean()
    q = 1.0 - 1.0 / block
    spec = np.fft.rfft(u)
    circ = np.fft.irfft(spec * np.conj(spec), n) / n     # circular autocovariances, lags 0..n-1
    h = np.arange(1, n)
    return float(circ[0] + 2 * np.sum((1 - h / n) * q ** h * circ[1:]))


def mbb_variance(x: np.ndarray, block: int) -> float:
    """Var*(sqrt(n) mean*) for the moving-block bootstrap with n/block independent blocks."""
    n = len(x)
    sums = np.convolve(x, np.ones(block), mode="valid")       # all n-b+1 block sums
    return float(sums.var() / block)


def mismatch(case, n, rng):
    v = true_lrv_mean(case, n) if case not in ("ar_t9", "garch") else (true_lrv_mean("ar_pos", n) if case == "ar_t9" else 1.0)
    lag = methods.RULES["lag_locked"](n)
    blk = methods.RULES["sb_long_block"](n)
    mb = methods.RULES["mbb_block"](n)
    xs = draw(case, n, DATASETS, rng)
    data_bart, sb_var, boot_bart, mbb_var, boot_mbb = [], [], [], [], []
    for i, x in enumerate(xs):
        u = x - x.mean()
        data_bart.append(bartlett_lrv(u, lag))
        sb_var.append(sb_variance(x, blk))
        idx = methods.sb_indices(n, blk, int(rng.integers(2 ** 62)))[:INNER]
        xb = x[idx]
        ub = xb - xb.mean(axis=1, keepdims=True)
        boot_bart.append(bartlett_lrv(ub, lag).mean())
        mbb_var.append(mbb_variance(x, mb))
        idm = methods.mbb_indices(n, mb, int(rng.integers(2 ** 62)))[:INNER]
        xm = x[idm]
        boot_mbb.append(block_sum_lrv(xm - xm.mean(axis=1, keepdims=True), mb).mean())
    data_bart, sb_var, boot_bart = map(np.asarray, (data_bart, sb_var, boot_bart))
    mbb_var, boot_mbb = np.asarray(mbb_var), np.asarray(boot_mbb)
    return {"V_n": v, "E_bartlett_over_V": float(data_bart.mean() / v), "E_sbvar_over_V": float(sb_var.mean() / v),
            "E_boot_bartlett_over_sbvar": float(np.mean(boot_bart / sb_var)),
            "sd_log_bartlett": float(np.std(np.log(data_bart))),
            "E_mbbvar_over_V": float(mbb_var.mean() / v),
            "E_boot_blocksum_over_mbbvar": float(np.mean(boot_mbb / mbb_var))}


def main():
    t0 = time.process_time()
    from pathlib import Path
    results = Path(__file__).resolve().parent / "results"
    fixedb = methods.compute_fixedb_table(int(np.random.SeedSequence([registry.DEV_SEED, registry.STAGE_CODES["fixedb"]])
                                              .generate_state(1, dtype=np.uint64)[0] >> 1))
    atomic_write_json(methods.FIXEDB_TABLE, fixedb)
    rng = np.random.default_rng([registry.DEV_SEED, registry.STAGE_CODES["fixedb"], 2])
    analytic = {f"{c}|{n}": mismatch(c, n, rng) for c in IN_SCOPE for n in (252, 1000)}
    out = {"fixedb": fixedb, "studentizer_consistency_mean": analytic, "datasets": DATASETS, "inner": INNER,
           "kv2005_polynomial_recollection_UNVERIFIED": {
               "cv95(b)": "1.6449 + 2.1859b + 0.3142b^2 - 0.3427b^3",
               "cv975(b)": "1.9600 + 2.9694b + 0.4160b^2 - 0.5324b^3",
               "evaluated": {n: {"cv95": 1.6449 + 2.1859 * b + .3142 * b * b - .3427 * b ** 3,
                                 "cv975": 1.96 + 2.9694 * b + .416 * b * b - .5324 * b ** 3}
                             for n, b in ((k, v["b"]) for k, v in fixedb["table"].items())},
               "status": "comparison only; D1 uses the simulated exact-n values"}}
    atomic_write_json(results / "stage1_analytics.json", out)
    cpu = time.process_time() - t0
    CpuLedger(results / "cpu_ledger.json", registry.BUDGET["cpu_seconds"],
              registry.BUDGET["stop_new_jobs_above_seconds"]).record("stage1", cpu)
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(main(), indent=1))
