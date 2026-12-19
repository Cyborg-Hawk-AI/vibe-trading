"""Phase 1C.5 development runner: stages under the fail-closed CPU ledger, results to results/*.json."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

from autotrader.research_dev.phase1c5 import alpha, common, eligibility, multiplicity, prereg, selection

WORKERS = 5


def jobs(stage: str, scale: float = 1.0) -> list[tuple]:
    N = lambda v: max(10, int(v * scale))  # noqa: E731
    if stage == "alpha":
        out = [(alpha.run_cell, (r, d, n, N(prereg.ALPHA["N"]))) for r in prereg.ALPHA["residuals"]
               for d in prereg.ALPHA["designs"] for n in prereg.ALPHA["n"]]
        out += [(alpha.run_cell, ("iid", "base", n, N(prereg.ALPHA["N"]), s)) for s in ("omitted_factor", "beta_break")
                for n in prereg.ALPHA["n"]]
        out += [(alpha.run_cell, ("t3", "base", n, N(prereg.ALPHA["N"]), "t3_residuals")) for n in prereg.ALPHA["n"]]
        return out
    if stage == "tail":
        return [(multiplicity.tail_cell, (c, N(prereg.TAIL["N"]))) for c in prereg.TAIL["cases"]]
    if stage == "family":
        out = []
        for key, Ks in prereg.FAMILY["cells"].items():
            n = int(key[1:])
            for K in Ks:
                reps = prereg.FAMILY["N"]["K1000"] if K == 1000 else prereg.FAMILY["N"]["default"]
                out += [(multiplicity.family_cell, (K, n, rho, pi1, N(reps))) for rho in prereg.FAMILY["rho"]
                        for pi1 in prereg.FAMILY["pi1"]]
        return out
    if stage == "selection":
        return [(selection.selection_cell, (K, rho, kind, sc, N(prereg.SELECTION["N"])))
                for K in prereg.SELECTION["K"] for rho in prereg.SELECTION["rho"]
                for kind in prereg.SELECTION["returns"] for sc in prereg.SELECTION["scenarios"]]
    if stage == "eligibility":
        E = prereg.ELIGIBILITY
        return [(eligibility.eligibility_cell, (c, n, e, N(E["N"]))) for c in E["in_scope"] + E["out_of_scope"]
                for n in E["n"] for e in E["estimands"]]
    raise ValueError(stage)


def _call(fn, args):
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    t0 = time.process_time()
    res = fn(*args)
    res["job_cpu"] = time.process_time() - t0
    return res


def execute(stage: str, projected: float, scale: float = 1.0, save: bool = True) -> list[dict]:
    led = common.ledger()
    led.admit(projected)
    todo = jobs(stage, scale)
    results = []
    t_parent = time.process_time()
    with ProcessPoolExecutor(WORKERS) as pool:
        futs = [pool.submit(_call, fn, args) for fn, args in todo]
        for f in as_completed(futs):
            results.append(f.result())
    cpu = sum(r["job_cpu"] for r in results) + (time.process_time() - t_parent)
    led.record(f"{stage}{'' if scale == 1 else f'@{scale}'}", cpu)
    if save:
        common.atomic_write_json(common.RESULTS / f"{stage}.json",
                                 {"prereg_digest": prereg.digest(), "version": prereg.VERSION, "cpu_seconds": cpu,
                                  "cells": results})
    print(json.dumps({"stage": stage, "scale": scale, "cells": len(results), "cpu_seconds": round(cpu, 1),
                      "ledger_used": round(led.used, 1)}))
    return results


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("stage", choices=["bench", "alpha", "tail", "family", "selection", "eligibility"])
    p.add_argument("--projected", type=float, default=600.0)
    a = p.parse_args(argv)
    if a.stage == "bench":
        for st, sc in (("alpha", .02), ("tail", .002), ("family", .01), ("selection", .01), ("eligibility", .02)):
            res = execute(st, 120.0, sc, save=False)
            full = sum(r["job_cpu"] / sc for r in res)
            print(json.dumps({"bench": st, "projected_full_cpu_seconds": round(full)}))
        return 0
    execute(a.stage, a.projected)
    return 0


if __name__ == "__main__":
    sys.exit(main())
