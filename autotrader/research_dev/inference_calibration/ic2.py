"""IC-2 (pre-declared after IC-1, before any IC-2 simulation): does a Dimson lagged-beta regression remove the
stale-price intercept bias found in IC-1, and which gated estimator is then valid everywhere it does not refuse?

Motivation (IC-1, unchanged): with 30% stale strategy prices and a drifting benchmark, every estimator over-
rejected (7-10.5%) because the synchronous intercept is biased by (1 - beta_hat) x drift. IC-1's own verdict (no
default procedure) stands; IC-2 is a new study with its own seed and is not a re-selection of IC-1.

  OMP_NUM_THREADS=1 python -m autotrader.research_dev.inference_calibration.ic2 OUT --workers 4
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from scipy import stats

from autotrader.research_dev.inference_calibration import core, design as d1
from autotrader.research_dev.phase1c5 import common

SEED = 20261216
REPS = 10000
NS = d1.NS
DGPS = d1.DGPS
CLASSES = d1.CLASSES
WINDOWS = d1.WINDOWS
REGRESSIONS = {"SYNC": 0, "DIMSON2": 2}            # number of lagged benchmark terms
ESTIMATORS = ("OLS_IID", "PW_NW", "EWC_T", "EWC_Q12", "PW_NW|rho<=.7", "EWC_T|rho<=.7", "EWC_Q12|rho<=.7")
SELECTION_RULE = ("Default = the (regression, estimator) pair valid (calibrated, conservative or refused_majority) in "
                  "every cell of every class at every n; ties by highest median unconditional power over benign cells, "
                  "then SYNC before DIMSON2, then the estimator order above. Classes where the default refuses a majority "
                  "are DISQUALIFIED for formal inference. If no pair qualifies, no default is adopted.")
CHUNK = 250


def digest() -> str:
    body = {k: v for k, v in globals().items() if k.isupper() and k != "CHUNK"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def alpha_influence_lags(y, f, lags):
    """Intercept of y on [1, f_t, ..., f_{t-lags}] (first `lags` rows dropped) and its influence series."""
    R, n = y.shape
    cols = [np.ones((R, n - lags))] + [f[:, lags - j:n - j] for j in range(lags + 1)]
    x = np.stack(cols, axis=2)
    yy = y[:, lags:]
    m = n - lags
    inv = np.linalg.inv(np.einsum("rti,rtj->rij", x, x))
    coef = np.einsum("rij,rtj,rt->ri", inv, x, yy)
    e = yy - np.einsum("rti,ri->rt", x, coef)
    infl = np.einsum("rti,ri->rt", x, inv[:, 0, :] * m) * e
    s2 = (e * e).sum(1) / (m - x.shape[2])
    return coef[:, 0], infl - infl.mean(1, keepdims=True), np.sqrt(s2 * inv[:, 0, 0]), m


def _estimators(est, u, se_iid, m, k):
    z1, z2 = stats.norm.isf(.05), stats.norm.isf(.025)
    ac = core.autocov(u)
    rho = core.rho1(ac)
    rc = np.clip(rho, -.97, .97)
    v = u[:, 1:] - rc[:, None] * u[:, :-1]
    acv = core.autocov(v - v.mean(1, keepdims=True))
    lrv_v = np.maximum(core._bartlett(acv, core.andrews_lag(core.rho1(acv), m - 1)), 0)
    nu = common.ewc_nu(m)
    base = {"OLS_IID": (se_iid, stats.t.isf(.05, m - k), stats.t.isf(.025, m - k)),
            "PW_NW": (np.sqrt(lrv_v / (1 - rc) ** 2 / m), z1, z2),
            "EWC_T": (np.sqrt(common.ewc_lrv(u, nu) / m), stats.t.isf(.05, nu), stats.t.isf(.025, nu)),
            "EWC_Q12": (np.sqrt(common.ewc_lrv(u, 12) / m), stats.t.isf(.05, 12), stats.t.isf(.025, 12))}
    out = {k_: (s, c1, c2, np.zeros(len(est), bool)) for k_, (s, c1, c2) in base.items()}
    for b in ("PW_NW", "EWC_T", "EWC_Q12"):
        s, c1, c2, _ = out[b]
        out[f"{b}|rho<=.7"] = (s, c1, c2, rho > .7)
    return out


def run_cell(cell: dict, reps: int = REPS) -> dict:
    t0 = time.process_time()
    g = np.random.default_rng(np.random.SeedSequence([SEED, cell["index"]]))
    pieces = {r: [] for r in REGRESSIONS}
    for _ in range(reps // CHUNK):
        y, f = core.sample(cell["dgp"], cell["n"], CHUNK, g)
        for reg, lags in REGRESSIONS.items():
            est, u, se, m = alpha_influence_lags(y, f, lags)
            pieces[reg].append((est, _estimators(est, u, se, m, lags + 2)))
    res = {}
    for reg, ps in pieces.items():
        est = np.concatenate([p[0] for p in ps])
        delta = 2.5 * float(est.std(ddof=1))
        for name in ESTIMATORS:
            s = np.concatenate([p[1][name][0] for p in ps])
            c1 = np.concatenate([np.broadcast_to(p[1][name][1], p[0].shape) for p in ps])
            c2 = np.concatenate([np.broadcast_to(p[1][name][2], p[0].shape) for p in ps])
            ref = np.concatenate([p[1][name][3] for p in ps]) | ~np.isfinite(s) | (s <= 0)
            ok = ~ref
            used = int(ok.sum())
            sk = int(np.sum(ok & (est > c1 * s)))
            ck = int(np.sum(ok & (np.abs(est) <= c2 * s)))
            pk = int(np.sum(ok & (est + delta > c1 * s)))
            res[f"{reg}:{name}"] = {"used": used, "refused": int(ref.sum()), "size_rate": sk / used if used else None,
                                    "coverage_rate": ck / used if used else None, "power_unconditional": pk / reps,
                                    "verdict": core.verdict(sk, ck, used, int(ref.sum()), reps, WINDOWS)}
        res[f"{reg}:bias"] = {"mean": float(est.mean()), "mc_se": float(est.std(ddof=1) / np.sqrt(len(est)))}
    return {"cell": cell, "digest": digest(), "results": res, "cpu_seconds": time.process_time() - t0}


def analyze(cells: list[dict]) -> dict:
    cls_of = {d: c for c, ds in CLASSES.items() for d in ds}
    pairs = [f"{r}:{e}" for r in REGRESSIONS for e in ESTIMATORS]
    summ = {}
    for p in pairs:
        rows = [(c["cell"], c["results"][p]) for c in cells]
        invalid = sorted(f"{c['dgp']}@{c['n']}" for c, r in rows if r["verdict"] == "invalid")
        refused = sorted(f"{c['dgp']}@{c['n']}" for c, r in rows if r["verdict"] == "refused_majority")
        benign = [r["power_unconditional"] for c, r in rows if cls_of[c["dgp"]] == "benign"]
        summ[p] = {"valid_everywhere": not invalid, "invalid_cells": invalid, "refused_majority_cells": refused,
                   "median_power_benign": statistics.median(benign)}
    order = {p: i for i, p in enumerate(pairs)}
    eligible = sorted([p for p, s in summ.items() if s["valid_everywhere"]],
                      key=lambda p: (-round(summ[p]["median_power_benign"], 3), order[p]))
    default = eligible[0] if eligible else None
    disq = sorted({cls_of[c.split("@")[0]] + ":" + c for c in summ[default]["refused_majority_cells"]}) if default else []
    bias = {f"{c['cell']['dgp']}@{c['cell']['n']}": {r: c["results"][f"{r}:bias"] for r in REGRESSIONS} for c in cells}
    return {"digest": digest(), "eligible": eligible, "default": default, "disqualified_cells": disq,
            "summary": summ, "bias": bias}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    for v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        if os.environ.get(v) != "1":
            raise SystemExit(f"{v}=1 required")
    cd = a.out / "cells"
    cd.mkdir(parents=True, exist_ok=True)
    cells = [{"index": i, "dgp": dg, "n": n} for i, (dg, n) in enumerate((dg, n) for dg in DGPS for n in NS)]
    todo = [c for c in cells if not (cd / f"{c['index']:03}.json").exists()]
    with ProcessPoolExecutor(a.workers) as pool:
        for c, r in zip(todo, pool.map(run_cell, todo)):
            tmp = cd / f"{c['index']:03}.tmp"
            tmp.write_text(json.dumps(r, sort_keys=True))
            os.replace(tmp, cd / f"{c['index']:03}.json")
    done = [json.loads(p.read_text()) for p in sorted(cd.glob("*.json"))]
    res = analyze(done)
    (a.out / "analysis.json").write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: res[k] for k in ("eligible", "default", "disqualified_cells")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
