"""Independent assessment of a completed 1C.5 confirmation from block files only (PROTOCOL.md section 4).
Counts are summed across blocks; continuous claims use batch means over the independent blocks. Simultaneity is
Bonferroni within each claim. A numerical pass is evidence for the independent reviewer, never a qualification."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4.evidence import cp_lower, cp_upper
from autotrader.research_dev.phase1c5.final import design

WINDOWS = {"size": (.04, .06), "cover": (.935, .965), "refused": (0.0, .005)}
TAIL_LEVELS = ("0.005", "0.001", "0.00025")
FDR_MAX, NULL_REJECT_MAX, BIAS_SE = .06, .06, 3.0


def load_blocks(run: Path, cell: dict) -> list[dict]:
    d = run / "blocks" / f"{cell['index']:03}"
    files = [d / f"{b:03}.json" for b in range(cell["blocks"])]
    missing = [f.name for f in files if not f.exists()]
    if missing:
        raise ValueError(f"cell {cell['index']} incomplete: {len(missing)} blocks missing")
    out = [json.loads(f.read_text()) for f in files]
    if any(b["stats"]["N"] != cell["block_size"] for b in out):
        raise ValueError(f"cell {cell['index']}: block size differs from the design")
    return [b["stats"] for b in out]


def _interval(k: int, n: int, tail: float, extra: int = 0) -> tuple[float, float]:
    return cp_lower(k, n, tail), cp_upper(min(k + extra, n), n, tail)


def assess_a(cs, run):
    tail = .05 / (len(cs) * 8)                 # 1C.3 rule: two-sided simultaneous CP over cells x 8 endpoints
    rows = []
    for c in cs:
        bl = load_blocks(run, c)
        N = sum(b["N"] for b in bl)
        for eff in bl[0]["effects"]:
            k = {m: sum(b["effects"][eff][m] for b in bl) for m in ("reject", "cover2", "cover1", "refused")}
            checks = {"refused": (k["refused"], WINDOWS["refused"], 0)}
            checks.update({m: (k[m], WINDOWS["cover"], k["refused"]) for m in ("cover2", "cover1")})
            if float(eff) == 0.0:
                checks["size"] = (k["reject"], WINDOWS["size"], k["refused"])
            for name, (cnt, (lo_req, hi_req), extra) in checks.items():
                lo, hi = _interval(cnt, N, tail, extra)
                rows.append({"cell": c["index"], "effect": eff, "endpoint": name, "observed": cnt / N,
                             "interval": [lo, hi], "pass": bool(lo_req <= lo and hi <= hi_req)})
    return rows


def assess_b1(cs, run):
    tail = .05 / (len(cs) * 2 * len(TAIL_LEVELS))   # one-sided simultaneous upper bound
    rows = []
    for c in cs:
        bl = load_blocks(run, c)
        N = sum(b["N"] for b in bl)
        for e in bl[0]["estimands"]:
            refused = sum(b["estimands"][e]["refused"] for b in bl)
            for a in TAIL_LEVELS:
                k = sum(b["estimands"][e]["levels"][a] for b in bl)
                up = cp_upper(min(k + refused, N), N, tail)
                rows.append({"cell": c["index"], "estimand": e, "level": float(a), "observed": k / N, "upper": up,
                             "pass": bool(k / N <= 1.2 * float(a) and up <= 2 * float(a))})
    return rows


def _batch_upper(values, tail):
    v = np.asarray(values, float)
    return float(v.mean() + stats.t.isf(tail, len(v) - 1) * v.std(ddof=1) / math.sqrt(len(v)))


def assess_b2(cs, run):
    tail = .05 / (len(cs) * 2)
    rows = []
    for c in cs:
        bl = load_blocks(run, c)
        for p in ("BH_D2", "BY_D2"):
            vals = [b["fdr"][p] for b in bl]
            up = _batch_upper(vals, tail)
            rows.append({"cell": c["index"], "procedure": p, "fdr": float(np.mean(vals)), "upper": up,
                         "pass": bool(up <= FDR_MAX)})
    return rows


def assess_c(cs, run):
    nulls = [c for c in cs if c["scenario"] == "null"]
    tail = .05 / max(len(nulls), 1)
    rows = []
    for c in cs:
        bl = load_blocks(run, c)
        N = sum(b["N"] for b in bl)
        bias = np.array([b["bias"] for b in bl])
        se = bias.std(ddof=1) / math.sqrt(len(bias))
        row = {"cell": c["index"], "scenario": c["scenario"], "bias": float(bias.mean()), "bias_mc_se": float(se),
               "bias_pass": bool(abs(bias.mean()) <= BIAS_SE * se)}
        if c["scenario"] == "null":
            k = sum(b["reject"] for b in bl)
            row.update(null_rejection=k / N, upper=cp_upper(k, N, tail))
            row["reject_pass"] = bool(row["upper"] <= NULL_REJECT_MAX)
        row["pass"] = row["bias_pass"] and row.get("reject_pass", True)
        rows.append(row)
    return rows


def assess_run(run: Path) -> dict:
    cs = design.cells()
    by = {k: [c for c in cs if c["claim"] == k] for k in design.CLAIMS}
    results = {"C5-A": assess_a(by["C5-A"], run), "C5-B1": assess_b1(by["C5-B1"], run),
               "C5-B2": assess_b2(by["C5-B2"], run), "C5-C": assess_c(by["C5-C"], run)}
    verdicts = {k: ("numerical_pass" if all(r["pass"] for r in v) else "numerical_fail") for k, v in results.items()}
    return {"matrix_digest": design.matrix_digest(), "verdicts": verdicts, "rows": results,
            "note": "numerical evidence for the independent reviewer; qualification is the reviewer's decision"}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    a = p.parse_args(argv)
    out = assess_run(a.run)
    (a.run / "assessment.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print(json.dumps(out["verdicts"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
