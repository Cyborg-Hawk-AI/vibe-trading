"""Apply IC-1's pre-declared verdict and selection rules to completed cells (synthetic results; publishable).

  python -m autotrader.research_dev.inference_calibration.analyze RUN_DIR OUT.json
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from autotrader.research_dev.inference_calibration import design

VALID = {"calibrated", "conservative", "refused_majority"}


def load(run: Path) -> list[dict]:
    meta = json.loads((run / "design.json").read_text())
    if meta["digest"] != design.digest():
        raise SystemExit("run belongs to a different design")
    cells = [json.loads(p.read_text()) for p in sorted((run / "cells").glob("*.json"))]
    if len(cells) != len(design.cells()):
        raise SystemExit(f"incomplete run: {len(cells)}/{len(design.cells())} cells")
    return cells


def analyze(cells: list[dict]) -> dict:
    cls_of = {d: c for c, ds in design.CLASSES.items() for d in ds}
    table, by_est = [], {e: [] for e in design.ESTIMATORS}
    for c in cells:
        for e, r in c["estimators"].items():
            row = {"dgp": c["cell"]["dgp"], "n": c["cell"]["n"], "class": cls_of[c["cell"]["dgp"]], "estimator": e,
                   "size": r["size_rate"], "coverage": r["coverage_rate"], "power": r["power_rate"],
                   "power_unconditional": r["power_unconditional"], "refused_share": r["refused"] / c["reps"],
                   "neg_alpha_reject": (r["reject_under_negative_alpha"] / r["used"]) if r["used"] else None,
                   "verdict": r["verdict"]}
            table.append(row)
            by_est[e].append(row)
    summary = {}
    for e, rows in by_est.items():
        per_class = {}
        for cl in design.CLASSES:
            rs = [r for r in rows if r["class"] == cl]
            per_class[cl] = {"valid_all": all(r["verdict"] in VALID for r in rs),
                             "invalid_cells": sorted(f"{r['dgp']}@{r['n']}" for r in rs if r["verdict"] == "invalid"),
                             "refused_majority_cells": sorted(f"{r['dgp']}@{r['n']}" for r in rs
                                                              if r["verdict"] == "refused_majority"),
                             "max_size": max((r["size"] for r in rs if r["size"] is not None), default=None),
                             "min_coverage": min((r["coverage"] for r in rs if r["coverage"] is not None), default=None)}
        benign = [r["power_unconditional"] for r in rows if r["class"] == "benign"]
        summary[e] = {"valid_everywhere": all(v["valid_all"] for v in per_class.values()),
                      "median_power_benign": statistics.median(benign), "classes": per_class}
    eligible = [e for e, s in summary.items() if s["valid_everywhere"]]
    complexity = {e: (1 if "|" not in e else 2) + (1 if e in ("CBB", "SUBSAMPLE", "PW_NW") or e.startswith("PW_NW") else 0)
                  for e in design.ESTIMATORS}
    chosen = sorted(eligible, key=lambda e: (-round(summary[e]["median_power_benign"], 3), complexity[e]))
    default = chosen[0] if chosen else None
    disqualified = []
    if default:
        for cl, v in summary[default]["classes"].items():
            if v["refused_majority_cells"]:
                disqualified.append({"class": cl, "cells": v["refused_majority_cells"]})
    return {"design_digest": design.digest(), "selection_rule": design.SELECTION_RULE, "eligible": eligible,
            "ranking": chosen, "default_procedure": default, "disqualified_for_formal_inference": disqualified,
            "summary": summary, "table": table}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args(argv)
    res = analyze(load(a.run))
    a.out.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: res[k] for k in ("eligible", "ranking", "default_procedure", "disqualified_for_formal_inference")},
                     indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
