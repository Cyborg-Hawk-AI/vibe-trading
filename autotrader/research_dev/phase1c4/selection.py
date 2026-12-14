"""E4: strategy selection and multiple testing under serial and cross-sectional dependence.

The frozen 1C.2 multiplicity calibration (``autotrader.stats.calibration.multiplicity_cell``)
covers strategies that are cross-correlated but IID in time, with IID t-test p-values. This
development study extends the scope to serially dependent (AR(1) .3), cross-correlated families
under the complete null (all means zero) and measures, per family size K and correlation rho:

* ``naive_selected``  select the strategy with the largest t statistic, then test it alone at .05
  with the D2 (EWC) test: the familywise error a user commits by "passing an individual test";
* ``bonferroni`` / ``holm`` / ``by``  frozen adjustments applied to D2 p-values (t_nu);
* ``romano_wolf``  frozen step-down max-t with joint stationary-bootstrap resampling (499 draws,
  block ceil(n^(1/3))), K <= 50 only (cost);
* ``winners_curse``  mean annualized Sharpe of the selected strategy under the null.

Development only. Genetic optimization, ML and parameter search need the search budget to be the
*effective* number of distinct hypotheses explored, declared before search; see the results doc.
"""

from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4 import methods, registry
from autotrader.research_dev.phase1c4.dgp import _arma
from autotrader.research_dev.phase1c4.estimators import ewc_lrv
from autotrader.research_dev.phase1c4.evidence import CpuLedger, atomic_write_json
from autotrader.stats import multiplicity as M  # frozen, read-only

RESULTS = Path(__file__).resolve().parent / "results"
N_OBS = 252
FAMILIES = (1, 10, 50, 200)
RHOS = (0.0, 0.5, 0.9)
RW_MAX_K = 50
RW_REPS = 300


def family(rng, reps, n, k, rho):
    common = rng.standard_normal((reps, n + 500, 1))
    idio = rng.standard_normal((reps, n + 500, k))
    eps = math.sqrt(rho) * common + math.sqrt(1 - rho) * idio
    return _arma((.3,), (), np.moveaxis(eps, 1, -1) * math.sqrt(1 - .09))[..., 500:]     # (reps, k, n)


def run(N=None):
    t0 = time.process_time()
    N = N or registry.PLAN["selection"]["N"]
    ledger = CpuLedger(RESULTS / "cpu_ledger.json", registry.BUDGET["cpu_seconds"], registry.BUDGET["stop_new_jobs_above_seconds"])
    ledger.admit(900.0)
    nu = methods.RULES["ewc_llsw"](N_OBS)
    out = {}
    for ki, k in enumerate(FAMILIES):
        for ri, rho in enumerate(RHOS):
            if k == 1 and rho:
                continue
            rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence([registry.DEV_SEED, registry.STAGE_CODES["selection"], ki, ri])))
            ts, sharpes, rw_hits, rw_done = [], [], 0, 0
            for start in range(0, N, 100):
                x = family(rng, min(100, N - start), N_OBS, k, rho)
                u = x - x.mean(axis=-1, keepdims=True)
                ts.append(math.sqrt(N_OBS) * x.mean(axis=-1) / np.sqrt(ewc_lrv(u, nu)))   # (chunk, k)
                sharpes.append(x.mean(axis=-1) / x.std(axis=-1))
                if 1 < k <= RW_MAX_K:
                    for r in range(min(len(x), RW_REPS - rw_done)):
                        rw = M.romano_wolf(x[r].T, resamples=499, seed=int(rng.integers(2 ** 62)),
                                           block=methods.RULES["sb_short_block"](N_OBS))
                        rw_hits += bool((rw["adjusted_p"] <= .05).any())
                        rw_done += 1
            t, sharpe = np.concatenate(ts), np.concatenate(sharpes)
            p = stats.t.sf(t, nu)
            best = t.argmax(axis=1)
            res = {"N": N, "naive_selected": float(np.mean(p[np.arange(N), best] <= .05)),
                   "unadjusted_any": float(np.mean((p <= .05).any(axis=1))),
                   "bonferroni": float(np.mean([(M.bonferroni(r) <= .05).any() for r in p])),
                   "holm": float(np.mean([(M.holm(r) <= .05).any() for r in p])),
                   "by": float(np.mean([(M.benjamini_yekutieli(r) <= .05).any() for r in p])),
                   "winners_curse_annual_sharpe": float(np.mean(sharpe[np.arange(N), best]) * math.sqrt(252))}
            if rw_done:
                res["romano_wolf"] = rw_hits / rw_done
                res["romano_wolf_N"] = rw_done
            res["mc_se_at_05"] = math.sqrt(.05 * .95 / N)
            out[f"K={k}|rho={rho}"] = res
    summary = {"n": N_OBS, "marginal_test": f"D2 EWC nu={nu}, t_nu", "serial": "AR(1) .3 Gaussian", "cells": out}
    atomic_write_json(RESULTS / "selection_summary.json", summary)
    ledger.record("selection", time.process_time() - t0)
    return summary


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=1))
