"""Read-only independent audit of the committed Phase 1C.3 raw cell evidence.

Does not rerun 1C.3 and never writes into ``autotrader/state/phase1c3_results``. It:

1. hashes every raw cell file (SHA-256 manifest);
2. validates provenance, the exact 360-cell matrix against the lock and every trial flag byte;
3. rebuilds counts from raw bytes and compares them with the stored counts;
4. re-assesses every cell with ``evidence.independent_assess`` (separate implementation) and
   compares the verdicts with the stored ``assessment``/``independent_assessment`` and summary;
5. checks the size/one-sided-coverage complement per trial in effect-0 cells, and shows that the
   two endpoints are not complements under alternatives;
6. replays a small deterministic sample of trials bit-for-bit with the frozen code and master
   seed (verification spot-check only, ``REPLAY_TRIALS`` per sampled cell).
"""

from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path

import numpy as np

from autotrader.research_dev.phase1c4.evidence import (
    EvidenceError, atomic_write_json, build_manifest, independent_assess, reconstruct_counts,
    validate_flags, validate_matrix,
)

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / "autotrader/state/phase1c3_results"
LOCK = ROOT / "autotrader/phase1c3_lock.json"
SUMMARY = ROOT / "autotrader/phase1c3_evidence/summary.json"
OUT = Path(__file__).resolve().parent / "results" / "audit_1c3"
EXPECTED_PROVENANCE = {"lock_commit": "6a0633e1c39f4ac469ea4caec878dcdf7d32880d", "master_seed": 7519487738292168936,
                       "protocol_sha256": "e31f3135cd669b89fd3602ffadace284b2a4caef7ccc9b6ca961fd7324955220",
                       "resamples": 1999,
                       "runtime": {"machine": "x86_64", "numpy": "2.2.6", "python": "3.12.14", "scipy": "1.18.1"}}
REPLAY_CELL_STRIDE = 10
REPLAY_TRIALS = (0, 17_499, 34_999)


def replay(spec, index, reps, master):
    """Frozen 1C.3 trial computation for selected replication indices (read-only import)."""
    from autotrader.stats.confirmation_1c3 import sample
    from autotrader.stats.returns import StatisticalRefusal
    from autotrader.stats.studentized import studentized_test
    true = spec["null"] + spec["effect"]
    flags = {}
    for rep in reps:
        data_seed, draw_seed = np.random.SeedSequence([master, index, rep]).spawn(2)
        try:
            r = studentized_test(sample(spec["case"], spec["n"], np.random.default_rng(data_seed)) + true,
                                 spec["estimand"], spec["null"], seed=int(draw_seed.generate_state(1, dtype=np.uint64)[0]))
        except StatisticalRefusal:
            flags[rep] = 8
        else:
            flags[rep] = (int(r["p_value"] <= .05) | (int(r["ci"][0] <= true <= r["ci"][1]) << 1)
                          | (int(r["one_sided_lower"] <= true) << 2))
    return flags


def main(do_replay: bool = True) -> dict:
    from autotrader.stats.confirmation_1c3 import LINEAR
    lock = json.loads(LOCK.read_text())
    files = sorted(RAW.glob("*.json"))
    manifest = build_manifest(RAW, files)
    cells, rows, problems = [], [], []
    endpoint_fail = {"size": 0, "power": 0, "coverage_two": 0, "coverage_one": 0, "refused": 0}
    stored_disagreements = 0
    complement = {"effect0_trials": 0, "effect0_mismatch": 0, "alt_trials": 0, "alt_both_false": 0, "alt_both_true": 0}
    replays = []
    for path in files:
        index = int(path.stem)
        d = json.loads(path.read_text())
        spec = d["spec"]
        cells.append(spec)
        if spec != lock["cells"][index]:
            problems.append(f"{path.name}: spec differs from lock cell {index}")
        if d["provenance"] != EXPECTED_PROVENANCE:
            problems.append(f"{path.name}: provenance differs")
        if d["next_replication"] != spec["replications"]:
            problems.append(f"{path.name}: incomplete")
        arr = validate_flags(base64.b64decode(d["trial_flags"], validate=True), spec["replications"])
        name = "size" if spec["effect"] == 0 else "power"
        counts = reconstruct_counts(arr, name)
        if counts != d["counts"]:
            problems.append(f"{path.name}: stored counts {d['counts']} != rebuilt {counts}")
        mine = independent_assess(spec, counts, len(lock["cells"]), LINEAR)
        for key, res in mine.items():
            if res["pass"] is False:
                endpoint_fail[key] += 1
            for stored in (d["assessment"], d["independent_assessment"]):
                if stored[key]["pass"] != res["pass"] or (
                        res["required"] is not None and
                        max(abs(a - b) for a, b in zip(stored[key]["simultaneous_interval"], res["interval"])) > 1e-9):
                    stored_disagreements += 1
        reject, cover1 = (arr & 1).astype(bool), (arr & 4).astype(bool)
        if spec["effect"] == 0:
            complement["effect0_trials"] += arr.size
            complement["effect0_mismatch"] += int(np.sum(reject == cover1))
        else:
            complement["alt_trials"] += arr.size
            complement["alt_both_true"] += int(np.sum(reject & cover1))
            complement["alt_both_false"] += int(np.sum(~reject & ~cover1))
        rows.append({"index": index, **spec, **{f"{k}_count": v for k, v in counts.items()},
                     **{f"{k}_rate": v / spec["replications"] for k, v in counts.items()},
                     "failed_endpoints": sorted(k for k, r in mine.items() if r["pass"] is False),
                     "intervals": {k: r["interval"] for k, r in mine.items()},
                     "required": {k: r["required"] for k, r in mine.items()}})
        if do_replay and index % REPLAY_CELL_STRIDE == 0:
            got = replay(spec, index, REPLAY_TRIALS, EXPECTED_PROVENANCE["master_seed"])
            replays.append({"cell": index, "trials": {str(r): [int(arr[r]), got[r]] for r in REPLAY_TRIALS},
                            "match": all(int(arr[r]) == got[r] for r in REPLAY_TRIALS)})
    try:
        validate_matrix(cells, lock["cells"])
        matrix_ok = True
    except EvidenceError as exc:
        matrix_ok, problems = False, problems + [str(exc)]
    summary = json.loads(SUMMARY.read_text())
    passing = sum(1 for r in rows if not r["failed_endpoints"])
    reported = {int(c["cell"].split(".")[0]): sorted(c["failed_endpoints"]) for c in summary["failed_cells"]}
    mine_failed = {r["index"]: r["failed_endpoints"] for r in rows if r["failed_endpoints"]}
    summary_identity_mismatches = sorted(k for k in set(reported) | set(mine_failed)
                                         if reported.get(k) != mine_failed.get(k))
    result = {
        "audited_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "raw_manifest_sha256": manifest["manifest_sha256"], "raw_files": manifest["count"],
        "matrix_exact": matrix_ok, "problems": problems,
        "endpoint_failures_independent": endpoint_fail, "cells_passing_all": passing,
        "stored_assessment_disagreements": stored_disagreements,
        "summary_failed_cell_identity_mismatches": summary_identity_mismatches,
        "summary_counts": {"n_failed": summary["n_failed"], "n_complete_reported_as_passing": summary["n_complete"],
                           "total_replications": summary["total_replications"]},
        "complement_check": complement,
        "replay_spot_check": {"cells": len(replays), "trials": len(replays) * len(REPLAY_TRIALS),
                              "all_match": all(r["match"] for r in replays), "details": replays},
        "runtime": {"python": sys.version.split()[0], "numpy": np.__version__},
        "limits": ["Raw files were committed by the run operator in 16122d2 after the run; their bytes are "
                   "verified internally consistent and replay-consistent on sampled trials, not proven to be "
                   "the unaltered on-box output.",
                   "AWS spend, instance termination and seed-supplier identity are not verifiable from the "
                   "repository; no AWS access was used."],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    atomic_write_json(OUT / "raw_manifest.json", manifest)
    atomic_write_json(OUT / "per_cell_summary.json", rows)
    atomic_write_json(OUT / "audit_result.json", result)
    return result


if __name__ == "__main__":
    r = main(do_replay="--no-replay" not in sys.argv)
    print(json.dumps({k: v for k, v in r.items() if k not in ("replay_spot_check",)}, indent=1))
    print("replay:", {k: v for k, v in r["replay_spot_check"].items() if k != "details"})
