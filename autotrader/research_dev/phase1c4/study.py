"""Progressive, paired, checkpointed Phase 1C.4 development study (local CPU only).

    python -m autotrader.research_dev.phase1c4.study stage1        # fixed-b table + studentizer analytics
    python -m autotrader.research_dev.phase1c4.study stage2        # screening, all candidates, shared data
    python -m autotrader.research_dev.phase1c4.study stage3        # pre-registered elimination (analysis only)
    python -m autotrader.research_dev.phase1c4.study stage4        # precision for survivors (budget-priority)
    python -m autotrader.research_dev.phase1c4.study stage5        # out-of-scope stress tests
    python -m autotrader.research_dev.phase1c4.study report        # tables + classification

Every job writes one compressed ``.npz`` per (stage, DGP, n, chunk) atomically (fsync + replace);
completed jobs are skipped on resume. All candidates see the same datasets (common random
numbers); bootstrap families share resample indices across candidates and across Sharpe shifts.
A persistent CPU ledger admits a job only if it fits under the pre-registered stop threshold.
"""

from __future__ import annotations

import io
import json
import math
import multiprocessing as mp
import sys
import time
from pathlib import Path

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4 import methods, registry
from autotrader.research_dev.phase1c4.dgp import IN_SCOPE, STRESS, draw, true_lrv_mean
from autotrader.research_dev.phase1c4.evidence import CpuLedger, EvidenceError, atomic_write_bytes, atomic_write_json

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
RAW = RESULTS / "raw"
LEDGER = RESULTS / "cpu_ledger.json"
ALL_DGPS = (*IN_SCOPE, *STRESS)
FAMILY_IDS = {"sb_long": 1, "sb_short": 2, "mbb": 3}
BOOT = {"A", "B", "C", "BC", "F"}
NON_BOOT = ("Z0", "D1", "D2")
GAUSSIAN_LINEAR = ("iid", "ar_pos", "ar_neg", "arma_neg", "arma_pos", "ar2", "ma_pos", "ma_neg")
S0 = registry.SHARPE_NULLS[1]
SHARPE_SHIFTS_FULL = tuple(sorted({round(nl + e, 12) for nl in registry.SHARPE_NULLS for e in registry.EFFECTS}))

# Measured CPU seconds per dataset (benchmark 2026-12-13, single thread, locked runtime).
COST_MEAN = {252: {"sb_long": .0222, "sb_short": .0214, "mbb": .0085, "nb": .0006},
             504: {"sb_long": .0397, "sb_short": .0377, "mbb": .0112, "nb": .0007},
             1000: {"sb_long": .0770, "sb_short": .0775, "mbb": .0213, "nb": .0008}}
COST_SHARPE_PER_SHIFT = {252: {"sb_long": .0186, "sb_short": .0188, "mbb": .0114, "nb": .0003},
                         504: {"sb_long": .0354, "sb_short": .0329, "mbb": .0181, "nb": .0004},
                         1000: {"sb_long": .0760, "sb_short": .0701, "mbb": .0364, "nb": .0004}}


def families(cands):
    fam = {f for f, (_, _, members) in methods.BOOT_FAMILIES.items() if any(c in cands for c, _ in members)}
    return fam | ({"nb"} if any(c in NON_BOOT for c in cands) else set())


def projected_cost(job) -> float:
    n, reps = job["n"], job["reps"]
    cost = 0.0
    for fam in families(job["candidates"]):
        if job["mean"]:
            cost += COST_MEAN[n][fam]
        cost += COST_SHARPE_PER_SHIFT[n][fam] * len(job["sharpe_shifts"])
    return 1.25 * reps * cost + 0.0002 * reps * n / 252 + 0.5   # 25% margin, DGP draw, overhead


def job_path(job) -> Path:
    return RAW / job["stage"] / f"{job['dgp']}_n{job['n']}_c{job['chunk']:03d}.npz"


def run_job(job) -> dict:
    """Worker: draw the chunk's datasets, evaluate candidates, write the checkpoint atomically."""
    t0 = time.process_time()
    code = registry.STAGE_CODES[job["stage_code_key"]]
    dgp_id = ALL_DGPS.index(job["dgp"])
    key = [registry.DEV_SEED, code, dgp_id, job["n"], job["chunk"]]
    data = draw(job["dgp"], job["n"], job["reps"], np.random.Generator(np.random.PCG64(np.random.SeedSequence(key + [0]))))
    cands = job["candidates"]
    out = {}
    for r in range(job["reps"]):
        seeds = {f: int(np.random.SeedSequence(key + [1, r, i]).generate_state(1, dtype=np.uint64)[0])
                 for f, i in FAMILY_IDS.items()}
        if job["mean"]:
            for c, rows in methods.evaluate(data[r], "mean", [0.0], seeds, cands).items():
                out.setdefault(f"mean|{c}", np.full((job["reps"], 1, 5), np.nan))[r] = rows
        if job["sharpe_shifts"]:
            for c, rows in methods.evaluate(data[r], "sharpe", job["sharpe_shifts"], seeds, cands).items():
                out.setdefault(f"sharpe|{c}", np.full((job["reps"], len(job["sharpe_shifts"]), 5), np.nan))[r] = rows
    cpu = time.process_time() - t0
    meta = {**job, "dev_seed": registry.DEV_SEED, "registry_sha256": registry.registry_digest(), "cpu_seconds": cpu,
            "numpy": np.__version__, "sample_moments": {"mean": float(data.mean()), "var": float(data.var())}}
    buf = io.BytesIO()
    np.savez_compressed(buf, meta=np.array(json.dumps(meta)), **{k: v.astype(np.float64) for k, v in out.items()})
    atomic_write_bytes(job_path(job), buf.getvalue())
    return {"job": str(job_path(job).relative_to(RESULTS)), "cpu": cpu}


def _init_worker():
    from autotrader.research_dev.phase1c4.evidence import apply_worker_limits
    apply_worker_limits(cpu_seconds=3 * 3600, address_bytes=3 * 1024 ** 3)


def execute(jobs, workers=5) -> dict:
    """Run jobs under the CPU ledger; returns completion statistics. Stops (never skips criteria) on budget."""
    ledger = CpuLedger(LEDGER, registry.BUDGET["cpu_seconds"], registry.BUDGET["stop_new_jobs_above_seconds"])
    # Reconcile: a checkpoint written by a worker whose result never reached the ledger (runner
    # interrupted) is charged from the CPU seconds stored in its own metadata.
    recorded = {j["job"] for j in ledger.jobs}
    for j in jobs:
        rel = str(job_path(j).relative_to(RESULTS))
        if job_path(j).exists() and rel not in recorded:
            with np.load(job_path(j)) as z:
                ledger.record(rel, json.loads(str(z["meta"]))["cpu_seconds"])
    todo = [j for j in jobs if not job_path(j).exists()]
    done, stopped = len(jobs) - len(todo), None
    ctx = mp.get_context("fork")
    with ctx.Pool(workers, initializer=_init_worker) as pool:
        inflight = {}
        queue = list(todo)
        while queue or inflight:
            while queue and len(inflight) < workers and stopped is None:
                job = queue[0]
                try:
                    ledger.admit(sum(inflight.values()) + projected_cost(job))
                except EvidenceError as exc:
                    stopped = {"reason": str(exc), "remaining_jobs": len(queue),
                               "remaining_projected_cpu": sum(projected_cost(j) for j in queue)}
                    break
                queue.pop(0)
                inflight[pool.apply_async(run_job, (job,))] = projected_cost(job)
            if stopped is not None and not inflight:
                break
            for handle in [h for h in inflight if h.ready()]:
                res = handle.get()
                del inflight[handle]
                ledger.record(res["job"], res["cpu"])
                done += 1
                if done % 10 == 0:
                    print(f"  {done}/{len(jobs)} jobs, ledger {ledger.used/3600:.3f} CPU-h", flush=True)
            time.sleep(0.05)
    return {"jobs": len(jobs), "completed": done, "stopped": stopped, "ledger_cpu_hours": ledger.used / 3600}


def make_jobs(stage, dgps, ns, n_total, chunk, candidates, mean=True, sharpe_shifts=(), stage_code_key=None):
    jobs = []
    for d in dgps:
        for n in ns:
            for c in range(math.ceil(n_total / chunk)):
                jobs.append({"stage": stage, "stage_code_key": stage_code_key or stage.split("_")[0], "dgp": d,
                             "n": n, "chunk": c, "reps": min(chunk, n_total - c * chunk),
                             "candidates": sorted(candidates), "mean": mean, "sharpe_shifts": list(sharpe_shifts)})
    return jobs


# ------------------------------------------------------------------ loading and metrics
def load(stage) -> dict:
    """{(estimand, cand, dgp, n): rows (N, S, 5)} concatenated over chunks; plus shifts."""
    acc, shifts = {}, {}
    for path in sorted((RAW / stage).glob("*.npz")):
        with np.load(path) as z:
            meta = json.loads(str(z["meta"]))
            shifts["sharpe"] = tuple(meta["sharpe_shifts"])
            for key in z.files:
                if key == "meta":
                    continue
                est, cand = key.split("|")
                acc.setdefault((est, cand, meta["dgp"], meta["n"]), []).append(z[key])
    return {k: np.concatenate(v) for k, v in acc.items()}, shifts


def wilson(k, n, z=2.5758):
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return centre - half, centre + half


def cell_metrics(rows: np.ndarray, truth: float, null: float) -> dict:
    o = methods.outcomes(rows, truth, null)
    n = rows.shape[0]
    res = {"N": n}
    for key in ("reject", "cover2", "cover1", "refused"):
        k = int(o[key].sum())
        res[key] = k / n
        res[f"{key}_se"] = math.sqrt(max(res[key] * (1 - res[key]), 1e-12) / n)
        res[f"{key}_count"] = k
    res["width2_mean"] = float(np.nanmean(o["width2"])) if np.isfinite(o["width2"]).any() else float("nan")
    est = rows[:, 0]
    res["bias"] = float(np.nanmean(est) - truth)
    res["bias_se"] = float(np.nanstd(est) / math.sqrt(max(np.isfinite(est).sum(), 1)))
    return res


def mean_rows_at(rows, effect):
    shifted = rows.copy()
    shifted[..., 0] += effect           # exact location equivariance of every mean candidate
    return shifted


def oracle_power(case, n, effect):
    v = true_lrv_mean(case, n)
    return float(stats.norm.sf(stats.norm.isf(.05) - effect * math.sqrt(n / v)))


def null_cells(data, estimand, cand, dgps, ns, shifts=None):
    """Yield (dgp, n, null, rows) for effect-0 cells."""
    for d in dgps:
        for n in ns:
            rows = data.get((estimand, cand, d, n))
            if rows is None:
                continue
            if estimand == "mean":
                yield d, n, 0.0, rows[:, 0]
            else:
                rounded = [round(s, 12) for s in shifts]
                for nl in registry.SHARPE_NULLS:
                    if round(nl, 12) in rounded:          # stress runs store the zero null only
                        yield d, n, nl, rows[:, rounded.index(round(nl, 12))]


def deviation(m):
    return max(abs(m["reject"] - .05) / .01, abs(m["cover2"] - .95) / .015, abs(m["cover1"] - .95) / .015)


def D_metric(data, estimand, cand, dgps, ns, shifts, idx=None):
    worst = 0.0
    for d, n, nl, rows in null_cells(data, estimand, cand, dgps, ns, shifts):
        r = rows if idx is None else rows[idx[(d, n)] % rows.shape[0]]
        worst = max(worst, deviation(cell_metrics(r, nl, nl)))
    return worst


def paired_D_se(data, estimand, cands, dgps, ns, shifts, best, draws=200, seed=0):
    """Dataset-bootstrap SE of D(c) - D(best), resampling shared datasets jointly across candidates."""
    rng = np.random.default_rng([registry.DEV_SEED, 99, seed])
    sizes = {(d, n): data[(estimand, best, d, n)].shape[0] for d in dgps for n in ns if (estimand, best, d, n) in data}
    diffs = {c: [] for c in cands}
    for _ in range(draws):
        idx = {k: rng.integers(0, v, v) for k, v in sizes.items()}
        base = D_metric(data, estimand, best, dgps, ns, shifts, idx)
        for c in cands:
            diffs[c].append(D_metric(data, estimand, c, dgps, ns, shifts, idx) - base)
    return {c: float(np.std(v, ddof=1)) for c, v in diffs.items()}


def stage3(stage="stage2") -> dict:
    data, shifts = load(stage)
    sh = shifts.get("sharpe", ())
    decision = {"stage": stage, "registry_sha256": registry.registry_digest(), "estimands": {}}
    for estimand in ("mean", "sharpe"):
        cands = sorted({c for (e, c, _, _) in data if e == estimand})
        if not cands:
            continue
        table, eliminated = {}, {}
        for c in cands:
            reasons = []
            for d, n, nl, rows in null_cells(data, estimand, c, IN_SCOPE, registry.SAMPLE_SIZES, sh):
                m = cell_metrics(rows, nl, nl)
                N = m["N"]
                if m["reject"] > .06 + 3 * math.sqrt(.06 * .94 / N):
                    reasons.append(f"size {m['reject']:.4f} high {d} n={n} null={nl:.4f}")
                if m["reject"] < .04 - 3 * math.sqrt(.04 * .96 / N):
                    reasons.append(f"size {m['reject']:.4f} low {d} n={n} null={nl:.4f}")
                band = 3 * math.sqrt(.05 * .95 / N)
                if not .935 - band <= m["cover2"] <= .965 + band:
                    reasons.append(f"cov2 {m['cover2']:.4f} {d} n={n} null={nl:.4f}")
                if m["refused"] > .005:
                    reasons.append(f"refusals {m['refused']:.4f} {d} n={n}")
            if estimand == "mean":
                for d in GAUSSIAN_LINEAR:
                    for n in registry.SAMPLE_SIZES:
                        rows = data[(estimand, c, d, n)][:, 0]
                        for e in (.10, .15):
                            m = cell_metrics(mean_rows_at(rows, e), e, 0.0)
                            if m["reject"] < oracle_power(d, n, e) - .05 - 3 * math.sqrt(.25 / m["N"]):
                                reasons.append(f"power {m['reject']:.3f} < oracle-.05 {d} n={n} e={e}")
            table[c] = {"D": D_metric(data, estimand, c, IN_SCOPE, registry.SAMPLE_SIZES, sh)}
            if reasons:
                eliminated[c] = reasons
        alive = [c for c in cands if c not in eliminated and c != "Z0"]
        survivors = []
        if alive:
            best = min(alive, key=lambda c: table[c]["D"])
            se = paired_D_se(data, estimand, alive, IN_SCOPE, registry.SAMPLE_SIZES, sh, best)
            for c in alive:
                table[c]["D_minus_best_se"] = se[c]
                if table[c]["D"] - table[best]["D"] <= 3 * se[c] or c == best:
                    survivors.append(c)
        decision["estimands"][estimand] = {"table": table, "eliminated": eliminated, "survivors": survivors,
                                           "note": "Z0 is a reference method and is never carried forward"}
    atomic_write_json(RESULTS / f"{stage}_stage3_decision.json", decision)
    return decision


def bootstrap_rank(dec, estimand):
    surv = dec["estimands"][estimand]["survivors"]
    fam_cost = {"A": 1, "C": 1, "B": 1, "BC": 1, "F": .35}
    return sorted([c for c in surv if c in BOOT], key=lambda c: (dec["estimands"][estimand]["table"][c]["D"], fam_cost[c]))


def stage4_jobs(dec) -> list:
    p = registry.PLAN["stage4"]
    jobs = []
    nb = sorted({c for e in ("mean", "sharpe") for c in dec["estimands"][e]["survivors"] if c in NON_BOOT} | {"Z0"})
    jobs += make_jobs("stage4_nb", IN_SCOPE, registry.SAMPLE_SIZES, p["non_bootstrap_N"], 2000, nb,
                      True, (0.0, S0), "stage4")
    jobs += make_jobs("stage4_nb_sharpe_power", IN_SCOPE, registry.SAMPLE_SIZES, p["sharpe_power_N_non_bootstrap"],
                      1000, nb, False, SHARPE_SHIFTS_FULL, "stage4")
    mean_boot, sharpe_boot = bootstrap_rank(dec, "mean"), bootstrap_rank(dec, "sharpe")
    if mean_boot:
        jobs += make_jobs("stage4_boot_mean_1", IN_SCOPE, registry.SAMPLE_SIZES, p["mean_bootstrap_N"], 100,
                          [mean_boot[0], *nb], True, (), "stage4")
    if sharpe_boot:
        jobs += make_jobs("stage4_boot_sharpe_1", IN_SCOPE, registry.SAMPLE_SIZES, p["sharpe_bootstrap_N"], 100,
                          [sharpe_boot[0], *nb], False, (0.0, S0), "stage4")
        jobs += make_jobs("stage4_boot_sharpe_power_1", p["sharpe_power_dgps"], (252, 1000),
                          p["sharpe_power_N_bootstrap"], 100, [sharpe_boot[0], *nb], False, SHARPE_SHIFTS_FULL, "stage4")
    for k, c in enumerate(mean_boot[1:], start=2):
        jobs += make_jobs(f"stage4_boot_mean_{k}", IN_SCOPE, registry.SAMPLE_SIZES, p["mean_bootstrap_N"], 100,
                          [c, *nb], True, (), "stage4")
    for k, c in enumerate(sharpe_boot[1:], start=2):
        jobs += make_jobs(f"stage4_boot_sharpe_{k}", IN_SCOPE, registry.SAMPLE_SIZES, p["sharpe_bootstrap_N"], 100,
                          [c, *nb], False, (0.0, S0), "stage4")
    return jobs


def main(argv):
    cmd = argv[0]
    RESULTS.mkdir(parents=True, exist_ok=True)
    if cmd == "stage1":
        from autotrader.research_dev.phase1c4 import stage1
        print(json.dumps(stage1.main(), indent=1)[:4000])
    elif cmd == "stage2":
        p = registry.PLAN["stage2"]
        everything = sorted(methods.CANDIDATES)
        jobs = make_jobs("stage2", IN_SCOPE, registry.SAMPLE_SIZES, p["mean_N"], p["chunk"], everything, True, ())
        jobs += make_jobs("stage2_sharpe", IN_SCOPE, registry.SAMPLE_SIZES, p["sharpe_N"], p["chunk"], everything,
                          False, (0.0, S0), "stage2")
        print(json.dumps(execute(jobs), indent=1))
    elif cmd == "stage3":
        for stage in ("stage2", "stage2_sharpe"):
            dec = stage3(stage)
            print(json.dumps({e: {k: v for k, v in d.items() if k != "table"} | {"D": {c: round(t["D"], 3)
                              for c, t in d["table"].items()}} for e, d in dec["estimands"].items()}, indent=1))
    elif cmd == "stage4":
        dm = json.loads((RESULTS / "stage2_stage3_decision.json").read_text())
        ds = json.loads((RESULTS / "stage2_sharpe_stage3_decision.json").read_text())
        dec = {"estimands": {"mean": dm["estimands"]["mean"], "sharpe": ds["estimands"]["sharpe"]}}
        jobs = stage4_jobs(dec)
        # Within each pre-registered priority block, run chunk-major (all DGP x n cells advance together)
        # so that a budget stop leaves uniform precision across cells. Scheduling only; outputs unchanged.
        order = {s: i for i, s in enumerate(dict.fromkeys(j["stage"] for j in jobs))}
        jobs.sort(key=lambda j: (order[j["stage"]], j["chunk"]))
        atomic_write_json(RESULTS / "stage4_plan.json", {"jobs": len(jobs), "projected_cpu_s":
                          sum(projected_cost(j) for j in jobs), "stages": sorted({j["stage"] for j in jobs})})
        print(json.dumps(execute(jobs), indent=1))
    elif cmd == "stage5":
        cands = json.loads(argv[1]) if len(argv) > 1 else ["D2"]
        p = registry.PLAN["stage5"]
        jobs = make_jobs("stage5", tuple(STRESS), p["n"], p["N"], 250, cands, True, (0.0,), "stage5")
        print(json.dumps(execute(jobs), indent=1))
    elif cmd == "report":
        from autotrader.research_dev.phase1c4 import report
        report.main()
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
