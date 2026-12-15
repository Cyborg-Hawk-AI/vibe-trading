"""Run IC-1 with per-cell checkpoints (resume skips completed cells; a cell is all-or-nothing).

  OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python -m autotrader.research_dev.inference_calibration.run OUT --workers 4
"""
from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from autotrader.research_dev.inference_calibration import VERSION, core, design

CHUNK = 250


def run_cell(cell: dict, reps: int = design.REPS, boot: int = design.BOOT) -> dict:
    t0 = time.process_time()
    g = np.random.default_rng(np.random.SeedSequence([design.SEED, cell["index"]]))
    acc: dict[str, dict] = {}
    ests, rhos = [], []
    pieces = []
    for _ in range(reps // CHUNK):
        y, f = core.sample(cell["dgp"], cell["n"], CHUNK, g)
        est, u, se = core.alpha_influence(y, f)
        res, rho = core.estimators(est, u, se, g, boot)
        pieces.append(res)
        ests.append(est)
        rhos.append(rho)
    est_all = np.concatenate(ests)
    delta = design.POWER_TRUE_T * float(est_all.std(ddof=1))
    scale_n = {"SUBSAMPLE": np.sqrt(cell["n"])}
    for name in design.ESTIMATORS:
        e = np.concatenate([p[name][0] for p in pieces])
        s = np.concatenate([np.broadcast_to(p[name][1], p[name][0].shape) for p in pieces])
        c1 = np.concatenate([np.broadcast_to(p[name][2], p[name][0].shape) for p in pieces])
        c2 = np.concatenate([np.broadcast_to(p[name][3], p[name][0].shape) for p in pieces])
        ref = np.concatenate([p[name][4] for p in pieces]) | ~np.isfinite(s) | (s <= 0)
        ok = ~ref
        d = delta * scale_n.get(name, 1.0)
        size_k = int(np.sum(ok & (e > c1 * s)))
        cover_k = int(np.sum(ok & (np.abs(e) <= c2 * s)))
        power_k = int(np.sum(ok & (e + d > c1 * s)))
        neg_k = int(np.sum(ok & (e - d > c1 * s)))   # wrong-sign alternative: must not reject more than size
        used = int(ok.sum())
        acc[name] = {"used": used, "refused": int(ref.sum()), "size": size_k, "coverage": cover_k, "power_true_t_2.5": power_k,
                     "reject_under_negative_alpha": neg_k,
                     "size_rate": size_k / used if used else None, "coverage_rate": cover_k / used if used else None,
                     "power_rate": power_k / used if used else None,
                     "power_unconditional": power_k / reps,
                     "size_cp99": core.cp(size_k, used) if used else None, "coverage_cp99": core.cp(cover_k, used) if used else None,
                     "verdict": core.verdict(size_k, cover_k, used, int(ref.sum()), reps, design.WINDOWS)}
    rho_all = np.concatenate(rhos)
    return {"cell": cell, "version": VERSION, "design_digest": design.digest(), "reps": reps, "boot": boot,
            "alpha_hat_mc_sd": float(est_all.std(ddof=1)), "alpha_hat_bias": float(est_all.mean()),
            "bias_mc_se": float(est_all.std(ddof=1) / np.sqrt(len(est_all))), "delta": delta,
            "rho_hat_quantiles": {q: float(np.quantile(rho_all, q)) for q in (.05, .5, .95)},
            "estimators": acc, "cpu_seconds": time.process_time() - t0}


def _write(path: Path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, sort_keys=True))
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    for v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        if os.environ.get(v) != "1":
            raise SystemExit(f"{v}=1 required")
    (a.out / "cells").mkdir(parents=True, exist_ok=True)
    meta = a.out / "design.json"
    if meta.exists() and json.loads(meta.read_text())["digest"] != design.digest():
        raise SystemExit("output directory belongs to a different design")
    _write(meta, {"digest": design.digest(), "version": VERSION})
    todo = [c for c in design.cells() if not (a.out / "cells" / f"{c['index']:03}.json").exists()]
    todo.sort(key=lambda c: -c["n"])
    with ProcessPoolExecutor(a.workers) as pool:
        for c, r in zip(todo, pool.map(run_cell, todo)):
            _write(a.out / "cells" / f"{c['index']:03}.json", r)
            print(json.dumps({"cell": c, "cpu": round(r["cpu_seconds"], 1)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
