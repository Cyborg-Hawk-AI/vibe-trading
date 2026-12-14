"""Resumable, budget-enforced runner for the locked Phase 1C.4 confirmation.

``run``      verify the full authorization chain, then execute every cell under the signed caps.
``rehearse`` resource benchmark only. It uses a public non-confirmation seed, a few blocks per
             cell and a scratch directory outside the repository, and reports resource statistics
             only (no rates are computed or printed).

Enforcement (fail-closed):
* CPU: the parent polls aggregate user+system seconds of itself and every worker from /proc
  every 0.25 s, adding the CPU of earlier sessions (``ledger.json``). Reaching the cap kills the
  workers at once. A cell is admitted only if its projected cost fits under the cap.
* RAM: aggregate proportional set size (PSS) of the parent and workers. Exceeding the cap kills
  the workers.
* Storage: the run directory's bytes are checked before every checkpoint write and by the monitor.
Checkpoints are atomic and fsync'd, one per 5,000-replication block, so a kill loses at most the
blocks in flight. Resuming recomputes them from the same seeds, bit for bit.

Top-level imports are deliberately light. Spawned workers import this module, ``worker`` and
``kernel`` only (numpy and the stdlib); scipy, pandas and the frozen 1C.3 code stay in the parent.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import signal
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from pathlib import Path

from autotrader.research_dev.phase1c4.final import VERSION, kernel
from autotrader.research_dev.phase1c4.final.worker import (
    BudgetStop, atomic_write_json, dir_bytes, init, load_cell, run_cell)

THREAD_ENV = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
REHEARSAL_SEED = 0  # public; rehearsal output is never evidence
CLK = os.sysconf("SC_CLK_TCK")
# Conservative prior CPU per trial (microseconds at n = 1000) until a cell of that (case, n) finishes.
PRIOR_US = {"garch": 110, "garch_persist": 160, "ar_t9": 90, "ar_t5": 80, "ar_p60": 80, "ar_p90": 80, "iid_t3": 40}


def proc_cpu(pid: int) -> float:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / CLK
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return 0.0


def proc_pss_bytes(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
            if line.startswith("Pss:"):
                return int(line.split()[1]) * 1024
    except (FileNotFoundError, ProcessLookupError):
        return 0
    return 0


def cost_estimate(spec, per_trial_us: dict) -> float:
    us = per_trial_us.get((spec["case"], spec["n"]))
    if us is None:
        us = (PRIOR_US.get(spec["case"], 50) * spec["n"] / 1000 + 10) * 1.5
    return us * 1e-6


def _assess_completed(out: Path, index: int, spec: dict) -> None:
    """Parent-side: store the frozen 1C.3 ``assess`` output in a completed core cell."""
    from autotrader.stats.confirmation_1c3 import assess as frozen_assess
    path = out / "cells" / f"{index:04}.json"
    state = json.loads(path.read_text())
    if state["next_replication"] == spec["replications"] and spec["role"] == "core" and "assessment" not in state:
        state["assessment"] = json.loads(json.dumps(frozen_assess(
            {k: spec[k] for k in ("case", "n", "estimand", "null", "effect", "replications")}, state["counts"])))
        atomic_write_json(path, state)


def execute(cells, master: int, out: Path, provenance: dict, budget: dict, max_blocks=None, log=print) -> dict:
    """Run all cells under the caps; return the status record (also written to out/status.json)."""
    from autotrader.research_dev.phase1c4.final import ewc, generator
    for var in THREAD_ENV:
        if os.environ.get(var) != "1":
            raise BudgetStop(f"{var}=1 is required (single-threaded BLAS is part of the CPU budget)")
    out = Path(out)
    (out / "cells").mkdir(parents=True, exist_ok=True)
    ledger_path = out / "ledger.json"
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else {"sessions": []}
    prior_cpu = sum(s["cpu_seconds"] for s in ledger["sessions"])
    cap, ram, storage = budget["cpu_seconds"], budget["ram_mib"] * 2**20, budget["storage_mib"] * 2**20
    if prior_cpu >= cap:
        raise BudgetStop(f"CPU budget already exhausted ({prior_cpu:.0f}s of {cap}s)")
    pending = []
    for i, spec in enumerate(cells):
        path = out / "cells" / f"{i:04}.json"
        done = load_cell(path, spec, provenance)[0].size
        if done == spec["replications"]:
            _assess_completed(out, i, spec)
        remaining = spec["replications"] - done
        if max_blocks is not None:
            remaining = min(remaining, max_blocks * kernel.BLOCK)
        if remaining > 0:
            pending.append((i, spec, remaining))
    pending.sort(key=lambda t: -cost_estimate(t[1], {}) * t[2])  # expensive first: short tail, early refusal
    session = {"started": time.time(), "cpu_seconds": 0.0, "peak_pss_mib": 0.0, "peak_storage_mib": 0.0,
               "trials": 0, "version": VERSION, "workers": budget["workers"]}
    ledger["sessions"].append(session)
    per_trial_us, inflight, status = {}, {}, "complete"
    t_self0 = time.process_time()
    pool = ProcessPoolExecutor(max_workers=budget["workers"], mp_context=mp.get_context("spawn"),
                               initializer=init, initargs=(int(cap - prior_cpu) + 1,))
    last_cpu = {}  # pid -> last observed CPU; kept after a worker exits, so its CPU stays counted

    def used_cpu():
        procs = list(getattr(pool, "_processes", None) or {})
        for p in procs:
            last_cpu[p] = max(last_cpu.get(p, 0.0), proc_cpu(p))
        return prior_cpu + (time.process_time() - t_self0) + sum(last_cpu.values()), procs

    def kill(procs):
        for p in procs:
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass

    try:
        queue = list(pending)
        while queue or inflight:
            used, procs = used_cpu()
            projected = sum(cost_estimate(s, per_trial_us) * r for _, s, r in inflight.values())
            while queue and len(inflight) < budget["workers"]:
                i, spec, remaining = queue[0]
                if used + projected + cost_estimate(spec, per_trial_us) * remaining > cap:
                    status = "budget_exhausted"
                    break
                queue.pop(0)
                fut = pool.submit(run_cell, i, spec, master, out, provenance, storage,
                                  generator.params(spec["case"]), ewc.critical_values(spec["n"]), max_blocks)
                inflight[fut] = (i, spec, remaining)
                projected += cost_estimate(spec, per_trial_us) * remaining
            if status == "budget_exhausted" and not inflight:
                break
            done, _ = wait(list(inflight), timeout=0.25, return_when=FIRST_COMPLETED)
            used, procs = used_cpu()
            pss = sum(proc_pss_bytes(p) for p in procs + [os.getpid()])
            stored = dir_bytes(out)
            session["peak_pss_mib"] = max(session["peak_pss_mib"], pss / 2**20)
            session["peak_storage_mib"] = max(session["peak_storage_mib"], stored / 2**20)
            if used >= cap or pss > ram or stored > storage:
                status = ("cpu_cap_reached" if used >= cap else "ram_cap_exceeded" if pss > ram
                          else "storage_cap_reached")
                kill(procs)
                break
            for fut in done:
                i, spec, remaining = inflight.pop(fut)
                result = fut.result()
                session["trials"] += result["trials"]
                if result["trials"]:
                    key = (spec["case"], spec["n"])
                    per_trial_us[key] = max(per_trial_us.get(key, 0), result["cpu"] / result["trials"] * 1e6 * 1.15)
                if max_blocks is None:
                    _assess_completed(out, i, spec)
            session["cpu_seconds"] = round(used - prior_cpu, 3)
            atomic_write_json(ledger_path, ledger)
    except BudgetStop as exc:
        status = f"stopped: {exc}"
    except Exception as exc:  # noqa: BLE001 - e.g. a worker killed by RLIMIT_CPU: keep checkpoints, report
        status = f"stopped: {type(exc).__name__}: {exc}"
    finally:
        used, procs = used_cpu()
        pool.shutdown(wait=False, cancel_futures=True)
        kill(procs)
        session.update(cpu_seconds=round(used - prior_cpu, 3), ended=time.time(), status=status)
        atomic_write_json(ledger_path, ledger)
    remaining = []
    for i, spec in enumerate(cells):
        path = out / "cells" / f"{i:04}.json"
        n_done = json.loads(path.read_text())["next_replication"] if path.exists() else 0
        if n_done < spec["replications"]:
            remaining.append({"index": i, "done": n_done, "remaining": spec["replications"] - n_done})
    record = {"status": "complete" if not remaining else status,
              "cpu_seconds_total": round(sum(s["cpu_seconds"] for s in ledger["sessions"]), 3), "cpu_cap": cap,
              "peak_pss_mib": round(max(s["peak_pss_mib"] for s in ledger["sessions"]), 1),
              "ram_cap_mib": budget["ram_mib"], "storage_mib": round(dir_bytes(out) / 2**20, 3),
              "storage_cap_mib": budget["storage_mib"], "workers": budget["workers"], "usd": 0,
              "trials_this_session": session["trials"],
              "remaining_cells": len(remaining), "remaining_trials": sum(r["remaining"] for r in remaining),
              "remaining_detail": remaining}
    atomic_write_json(out / "status.json", record)
    log(json.dumps({k: v for k, v in record.items() if k != "remaining_detail"}))
    return record


def main(argv=None) -> int:
    from autotrader.research_dev.phase1c4.final import authorization as auth, design
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("out", type=Path)
    h = sub.add_parser("rehearse")
    h.add_argument("out", type=Path)
    h.add_argument("--blocks", type=int, default=1, help="blocks per cell (5,000 trials each)")
    h.add_argument("--cpu", type=int, default=600)
    h.add_argument("--workers", type=int, default=3)
    a = p.parse_args(argv)
    cells = design.all_cells()
    if a.cmd == "run":
        facts = auth.verify_all()
        provenance = {"lock_commit": facts["lock_commit"], "master_seed": facts["seed"], "version": VERSION,
                      "protocol_sha256": facts["lock"]["protocol_sha256"],
                      "implementation_digest": facts["lock"]["implementation_digest"],
                      "matrix_digest": facts["lock"]["matrix_digest"], "runtime": auth.runtime()}
        a.out.mkdir(parents=True, exist_ok=True)
        atomic_write_json(a.out / "seed_provenance.json", facts["seed_provenance"] | {"revealed_seed": facts["seed"]})
        record = execute(cells, facts["seed"], a.out, provenance, facts["budget"])
        return 0 if record["status"] == "complete" else 3
    if a.out.resolve().is_relative_to(auth.ROOT.resolve()):
        p.error("rehearsal output must be outside the repository (it is not evidence)")
    provenance = {"rehearsal": True, "master_seed": REHEARSAL_SEED, "version": VERSION, "runtime": auth.runtime()}
    budget = {"cpu_seconds": a.cpu, "ram_mib": design.PROPOSED_BUDGET["ram_mib"],
              "storage_mib": design.PROPOSED_BUDGET["storage_mib"], "workers": a.workers}
    execute(cells, REHEARSAL_SEED, a.out, provenance, budget, max_blocks=a.blocks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
