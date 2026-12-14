"""Apply the pre-registered CRITERIA (prereg.py) mechanically to results/*.json -> results/evaluation.json."""

from __future__ import annotations

import json
import math

from autotrader.research_dev.phase1c5 import common, prereg

SIZE_W, COV_W = (.04, .06), (.935, .965)
FEAS_SIZE, FEAS_COV = (.0455, .0545), (.9455, .9545)


def _load(name):
    return json.loads((common.RESULTS / f"{name}.json").read_text())


def _outside(v, lo, hi, se):
    return v < lo - 2 * se or v > hi + 2 * se


def alpha() -> dict:
    cells = [c for c in _load("alpha")["cells"] if c["stress"] is None]
    out = {}
    for cand in prereg.ALPHA["candidates"]:
        fails = []
        for c in cells:
            e = c["candidates"][cand]["effects"]["0.0"]
            s, c2, c1 = e["reject"]["rate"], e["cover2"]["rate"], e["cover1"]["rate"]
            se = math.sqrt(.05 * .95 / c["N"])
            tag = f"{c['resid']}/{c['design']}/n{c['n']}"
            if not SIZE_W[0] <= s <= SIZE_W[1]:
                fails.append(f"{tag} size {s:.4f}")
            for nm, v in (("cov2", c2), ("cov1", c1)):
                if not COV_W[0] <= v <= COV_W[1]:
                    fails.append(f"{tag} {nm} {v:.4f}")
            if e["refused"]:
                fails.append(f"{tag} refusals {e['refused']}")
            if _outside(s, *FEAS_SIZE, se) or _outside(c2, *FEAS_COV, se) or _outside(c1, *FEAS_COV, se):
                fails.append(f"{tag} outside confirmation-feasible window by > 2 MC SE")
        out[cand] = {"development_supported": not fails, "cells": len(cells), "failures": fails}
    return out


def tail() -> dict:
    cells = _load("tail")["cells"]
    out = {}
    for lvl in prereg.TAIL["levels"]:
        bad = [f"{c['case']}/{e}" for c in cells for e in prereg.TAIL["estimands"]
               if not c["estimands"][e]["levels"][str(lvl)]["pass"]]
        out[str(lvl)] = {"tail_calibrated_dev": not bad, "failures": bad}
    ok = [float(k) for k, v in out.items() if v["tail_calibrated_dev"]]
    out["smallest_supported_level"] = min(ok) if ok else None
    return out


def family() -> dict:
    cells = _load("family")["cells"]
    out = {}
    for p in prereg.FAMILY["procedures"]:
        bad = [f"n{c['n']}/K{c['K']}/rho{c['rho']}/pi{c['pi1']}" for c in cells if not c["procedures"][p]["pass"]]
        out[p] = {"criterion": "family_fwer" if p in prereg.FAMILY["fwer_procedures"] else "family_fdr",
                  "development_supported": not bad, "failed_cells": bad, "cells": len(cells),
                  "max_error_rate": max(c["procedures"][p]["fwer" if p in prereg.FAMILY["fwer_procedures"] else "fdr"]
                                        ["rate"] if p in prereg.FAMILY["fwer_procedures"]
                                        else c["procedures"][p]["fdr"] for c in cells)}
    return out


def selection() -> dict:
    cells = _load("selection")["cells"]
    null = [c for c in cells if c["scenario"] == "null"]
    bad = [f"{c['returns']}/K{c['K']}/rho{c['rho']}" for c in null if not c["HOLDOUT"]["pass"]]
    return {"HOLDOUT": {"development_supported": not bad, "failed_cells": bad, "cells": len(null)},
            "NAIVE": {"max_null_rejection": max(c["NAIVE"]["reject"]["rate"] for c in null),
                      "role": "failure demonstration"},
            "HOLDOUT_REUSE5": {"max_null_rejection": max(c["REUSE5"]["reject"]["rate"] for c in null),
                               "role": "failure demonstration"},
            "MAXT_FULL": {"max_null_false_rejection": max(c["MAXT_FULL"]["false_rejection"]["rate"] for c in null),
                          "development_supported": False, "note": "inherits MAXT_MBB; no pre-registered pass rule"}}


def eligibility() -> dict:
    cells = _load("eligibility")["cells"]
    fails = []
    for c in cells:
        tag = f"{c['case']}/{c['estimand']}/n{c['n']}"
        pr = c["pass_rate"]["rate"]
        if c["in_scope"]:
            if pr < .90:
                fails.append(f"{tag} in-scope pass rate {pr:.3f}")
            s, cv = c["size_post_screen"]["rate"], c["cover2_post_screen"]
            if not SIZE_W[0] <= s <= SIZE_W[1]:
                fails.append(f"{tag} post-screen size {s:.4f}")
            if not COV_W[0] <= cv <= COV_W[1]:
                fails.append(f"{tag} post-screen coverage {cv:.4f}")
        elif c["case"] == "ar_p90":
            if pr > .10:
                fails.append(f"{tag} AR(.9) pass rate {pr:.3f}")
        elif pr >= .10 and c["size_post_screen"]["rate"] > .07:
            fails.append(f"{tag} out-of-scope post-screen size {c['size_post_screen']['rate']:.4f}")
    return {"development_supported": not fails, "failures": fails, "cells": len(cells)}


def main() -> dict:
    ev = {"prereg_digest": prereg.digest(), "version": prereg.VERSION, "alpha": alpha(), "tail": tail(),
          "family": family(), "selection": selection(), "eligibility": eligibility(),
          "qualification": "none: development evidence only (dev seed, self-implemented, no independent review)"}
    common.atomic_write_json(common.RESULTS / "evaluation.json", ev)
    return ev


if __name__ == "__main__":
    print(json.dumps(main(), indent=1))
