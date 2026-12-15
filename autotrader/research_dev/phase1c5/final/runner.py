"""Resumable, budget-enforced runner for the locked Phase 1C.5 confirmation (PROTOCOL.md section 3).

``run``       verify the full authorization chain, then run every block under the signed caps.
``rehearse``  resources only: public seed, a few blocks per cell, output outside the repository; prints no rates.

Enforcement reuses the Phase 1C.4 monitors: aggregate CPU of parent and workers (from /proc, every 0.25 s, plus
earlier sessions from ledger.json), aggregate PSS, run-directory bytes; any cap reached kills the workers. A block is
admitted only if its projected cost fits under the CPU cap. Each block is one atomic, fsync'd file; resuming reruns
only missing blocks, which are bit-identical because each block's generator depends only on (seed, claim, cell, block).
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

from autotrader.research_dev.phase1c4.final.runner import THREAD_ENV, proc_cpu, proc_pss_bytes
from autotrader.research_dev.phase1c4.final.worker import atomic_write_json, dir_bytes, init
from autotrader.research_dev.phase1c5.final import VERSION, design
from autotrader.research_dev.phase1c5.final.worker import run_block

REHEARSAL_SEED = 0
PRIOR_S = {"C5-A": 6.0, "C5-B1": 40.0, "C5-B2": 4.0, "C5-C": 6.0}   # conservative first-block CPU guesses


def _job(cell: dict, block: int, master: int, out: str, provenance: dict) -> dict:
    t0 = time.process_time()
    st = run_block(cell, block, master)
    rec = {"cell": cell["index"], "block": block, "provenance": provenance, "stats": st}
    path = Path(out) / "blocks" / f"{cell['index']:03}" / f"{block:03}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, rec)
    return {"claim": cell["claim"], "cpu": time.process_time() - t0}


def execute(cells, master: int, out: Path, provenance: dict, budget: dict, max_blocks=None, log=print) -> dict:
    for var in THREAD_ENV:
        if os.environ.get(var) != "1":
            raise SystemExit(f"{var}=1 is required")
    out.mkdir(parents=True, exist_ok=True)
    ledger_path = out / "ledger.json"
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else {"sessions": []}
    prior = sum(s["cpu_seconds"] for s in ledger["sessions"])
    cap, ram, storage = budget["cpu_seconds"], budget["ram_mib"] * 2**20, budget["storage_mib"] * 2**20
    if prior >= cap:
        raise SystemExit(f"CPU budget exhausted ({prior:.0f}s of {cap}s)")
    queue = []
    for c in cells:
        for b in range(c["blocks"] if max_blocks is None else min(c["blocks"], max_blocks)):
            if not (out / "blocks" / f"{c['index']:03}" / f"{b:03}.json").exists():
                queue.append((c, b))
    queue.sort(key=lambda t: -PRIOR_S[t[0]["claim"]])
    session = {"started": time.time(), "cpu_seconds": 0.0, "peak_pss_mib": 0.0, "blocks": 0, "version": VERSION}
    ledger["sessions"].append(session)
    per_block, inflight, status, last = {}, {}, "complete", {}
    t_self = time.process_time()
    pool = ProcessPoolExecutor(budget["workers"], mp_context=mp.get_context("spawn"), initializer=init,
                               initargs=(int(cap - prior) + 1,))

    def used():
        procs = list(getattr(pool, "_processes", None) or {})
        for p in procs:
            last[p] = max(last.get(p, 0.0), proc_cpu(p))
        return prior + (time.process_time() - t_self) + sum(last.values()), procs

    def kill(procs):
        for p in procs:
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass

    est = lambda claim: per_block.get(claim, PRIOR_S[claim])  # noqa: E731
    try:
        while queue or inflight:
            u, procs = used()
            projected = sum(est(c["claim"]) for c, _ in inflight.values())
            while queue and len(inflight) < budget["workers"]:
                c, b = queue[0]
                if u + projected + est(c["claim"]) > cap:
                    status = "budget_exhausted"
                    break
                queue.pop(0)
                inflight[pool.submit(_job, c, b, master, str(out), provenance)] = (c, b)
                projected += est(c["claim"])
            if status == "budget_exhausted" and not inflight:
                break
            done, _ = wait(list(inflight), timeout=0.25, return_when=FIRST_COMPLETED)
            u, procs = used()
            pss = sum(proc_pss_bytes(p) for p in procs + [os.getpid()])
            session["peak_pss_mib"] = max(session["peak_pss_mib"], pss / 2**20)
            if u >= cap or pss > ram or dir_bytes(out) > storage:
                status = "cpu_cap_reached" if u >= cap else "ram_cap_exceeded" if pss > ram else "storage_cap_reached"
                kill(procs)
                break
            for f in done:
                c, _ = inflight.pop(f)
                r = f.result()
                per_block[r["claim"]] = max(per_block.get(r["claim"], 0.0), r["cpu"] * 1.15)
                session["blocks"] += 1
            session["cpu_seconds"] = round(u - prior, 3)
            atomic_write_json(ledger_path, ledger)
    except Exception as exc:  # noqa: BLE001 - keep completed blocks, report
        status = f"stopped: {type(exc).__name__}: {exc}"
    finally:
        u, procs = used()
        pool.shutdown(wait=False, cancel_futures=True)
        kill(procs)
        session.update(cpu_seconds=round(u - prior, 3), ended=time.time(), status=status)
        atomic_write_json(ledger_path, ledger)
    missing = sum(1 for c in cells for b in range(c["blocks"] if max_blocks is None else min(c["blocks"], max_blocks))
                  if not (out / "blocks" / f"{c['index']:03}" / f"{b:03}.json").exists())
    record = {"status": "complete" if not missing else status, "missing_blocks": missing,
              "cpu_seconds_total": round(sum(s["cpu_seconds"] for s in ledger["sessions"]), 1), "cpu_cap": cap,
              "peak_pss_mib": round(max(s["peak_pss_mib"] for s in ledger["sessions"]), 1),
              "storage_mib": round(dir_bytes(out) / 2**20, 2), "workers": budget["workers"], "usd": 0,
              "per_block_cpu": {k: round(v / 1.15, 3) for k, v in per_block.items()}}
    atomic_write_json(out / "status.json", record)
    log(json.dumps(record))
    return record


def main(argv=None) -> int:
    from autotrader.research_dev.phase1c5.final import authorization as auth
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run").add_argument("out", type=Path)
    h = sub.add_parser("rehearse")
    h.add_argument("out", type=Path)
    h.add_argument("--blocks", type=int, default=1)
    h.add_argument("--cpu", type=int, default=900)
    h.add_argument("--workers", type=int, default=3)
    a = p.parse_args(argv)
    cells = design.cells()
    if a.cmd == "run":
        f = auth.verify_all()
        prov = {"lock_commit": f["lock_commit"], "version": VERSION, "matrix_digest": f["lock"]["matrix_digest"],
                "implementation_digest": f["lock"]["implementation_digest"]}
        return 0 if execute(cells, f["seed"], a.out, prov, f["budget"])["status"] == "complete" else 3
    if a.out.resolve().is_relative_to(auth.ROOT.resolve()):
        p.error("rehearsal output must be outside the repository (it is not evidence)")
    budget = dict(design.PROPOSED_BUDGET, cpu_seconds=a.cpu, workers=a.workers)
    execute(cells, REHEARSAL_SEED, a.out, {"rehearsal": True, "version": VERSION}, budget, max_blocks=a.blocks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
