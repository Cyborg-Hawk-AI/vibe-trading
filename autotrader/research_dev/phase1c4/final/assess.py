"""Independent assessment of a completed Phase 1C.4 confirmation from raw trial flags only.

Separate from the runner's code path: the runner stores the frozen 1C.3 ``assess`` output. This
module rebuilds counts from the flag bytes and recomputes acceptance with
``evidence.independent_assess``, which has its own Clopper-Pearson bisection and MA(inf) oracle.
It then compares the two cell by cell, writes the manifest, and gives separate mean and Sharpe
verdicts. A numerical pass is evidence for the independent reviewer, not a qualification.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import zlib
from pathlib import Path

import numpy as np

from autotrader.research_dev.phase1c4.evidence import (
    EvidenceError, atomic_write_json, build_manifest, independent_assess, seed_commitment)
from autotrader.research_dev.phase1c4.final import design
from autotrader.stats.confirmation_1c3 import LINEAR

ENDPOINT_BITS = {"rejection": 0, "coverage_two": 1, "coverage_one": 2}


def counts_from_bytes(raw: bytes, spec) -> dict:
    arr = np.frombuffer(raw, np.uint8)
    if arr.size != spec["replications"]:
        raise EvidenceError("flag length differs from replications")
    if ((arr > 7) & (arr != 8)).any():
        raise EvidenceError("invalid flag byte")
    bits = np.unpackbits(arr[:, None], axis=1, bitorder="little")
    refused = int(np.count_nonzero(arr == 8))
    rejection = "power" if spec["effect"] else "size"
    out = {rejection: int(bits[:, 0].sum()), "coverage_two": int(bits[:, 1].sum()),
           "coverage_one": int(bits[:, 2].sum()), "refused": refused}
    # Refusal byte 8 sets only bit 3, so it contributes to no other endpoint.
    if int(bits[:, 3].sum()) != refused:
        raise EvidenceError("refusal bit inconsistent")
    return out


def _intervals_agree(a: dict, b: dict) -> bool:
    for key, ra in a.items():
        rb = b[key]
        if ra["pass"] != rb["pass"] or abs(ra["simultaneous_interval"][0] - rb["interval"][0]) > 1e-7 \
                or abs(ra["simultaneous_interval"][1] - rb["interval"][1]) > 1e-7:
            return False
    return True


def assess_run(run: Path, expected_provenance: dict | None = None) -> dict:
    cells = design.all_cells()
    files = sorted((run / "cells").glob("*.json"))
    names = [f.name for f in files]
    if names != [f"{i:04}.json" for i in range(len(cells))]:
        raise EvidenceError(f"cell files do not match the {len(cells)}-cell matrix")
    seed_record = json.loads((run / "seed_provenance.json").read_text())
    if seed_commitment(seed_record["revealed_seed"], seed_record["revealed_salt_hex"]) != seed_record["commitment_sha256"]:
        raise EvidenceError("seed reveal does not match commitment")
    provenance, rows, disagreements = None, [], []
    trials = 0
    for i, (spec, f) in enumerate(zip(cells, files)):
        state = json.loads(f.read_text())
        if state["spec"] != spec or state["index"] != i:
            raise EvidenceError(f"{f.name}: spec differs from the locked matrix")
        provenance = provenance or state["provenance"]
        if state["provenance"] != provenance or provenance["master_seed"] != seed_record["revealed_seed"]:
            raise EvidenceError(f"{f.name}: provenance differs")
        raw = zlib.decompress(base64.b64decode(state["trial_flags_zlib_b64"], validate=True))
        counts = counts_from_bytes(raw, spec)
        if counts != state["counts"]:
            raise EvidenceError(f"{f.name}: stored counts differ from raw flags")
        trials += len(raw)
        row = {"index": i, **{k: spec[k] for k in ("role", "case", "n", "estimand", "null", "effect")},
               "replications": spec["replications"], "counts": counts,
               "rates": {k: v / spec["replications"] for k, v in counts.items()}}
        if spec["role"] == "core":
            ind = independent_assess(spec, counts, 360, LINEAR)
            row["independent"] = ind
            row["pass"] = all(v["pass"] is not False for v in ind.values())
            row["failed_endpoints"] = [k for k, v in ind.items() if v["pass"] is False]
            if not _intervals_agree(state["assessment"], ind):
                disagreements.append(i)
        rows.append(row)
    if expected_provenance and provenance != expected_provenance:
        raise EvidenceError("run provenance differs from the expected lock")
    verdict = {}
    for label, pick in (("mean", lambda r: r["estimand"] == "mean"), ("sharpe", lambda r: r["estimand"] == "sharpe")):
        core = [r for r in rows if r["role"] == "core" and pick(r)]
        failed = [{"index": r["index"], "case": r["case"], "n": r["n"], "null": r["null"], "effect": r["effect"],
                   "endpoints": r["failed_endpoints"]} for r in core if not r["pass"]]
        verdict[label] = {"cells": len(core), "failed_cells": len(failed), "failed": failed,
                          "numerical_result": "passed" if not failed and not disagreements else "failed",
                          "qualification": "pending independent reviewer decision"}
    manifest = build_manifest(run, files + [run / "seed_provenance.json", run / "ledger.json", run / "status.json"])
    result = {"trials": trials, "expected_trials": design.total_trials(), "cells": len(cells),
              "assessor_disagreements": disagreements, "verdict": verdict, "provenance": provenance,
              "manifest_sha256": manifest["manifest_sha256"],
              "stress_non_gating": [{k: r[k] for k in ("case", "n", "estimand", "rates")}
                                    for r in rows if r["role"] == "stress"]}
    if trials != design.total_trials():
        raise EvidenceError("total trials differ from the locked design")
    atomic_write_json(run / "manifest.json", manifest)
    atomic_write_json(run / "per_cell_summary.json", rows)
    atomic_write_json(run / "assessment.json", result)
    return result


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    a = p.parse_args(argv)
    r = assess_run(a.run)
    print(json.dumps({"trials": r["trials"], "disagreements": r["assessor_disagreements"],
                      "mean": r["verdict"]["mean"]["numerical_result"],
                      "sharpe": r["verdict"]["sharpe"]["numerical_result"],
                      "manifest_sha256": r["manifest_sha256"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
