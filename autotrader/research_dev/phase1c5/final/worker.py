"""One seed block of the 1C.5 confirmation -> sufficient statistics (worker process side).

Every block reuses the pre-registered development cell function unchanged, with the development seed replaced by a
generator derived from the reviewer's master seed: SeedSequence([master, stage, cell_index, block]). Blocks are
independent, so counts add and block means are i.i.d. (batch means for continuous claims)."""
from __future__ import annotations

import numpy as np

from autotrader.research_dev.phase1c5 import common
from autotrader.research_dev.phase1c5.final.design import CLAIMS


def block_generator(master: int, claim: str, cell_index: int, block: int) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence([int(master), CLAIMS[claim][0],
                                                                        int(cell_index), int(block)])))


def run_block(cell: dict, block: int, master: int) -> dict:
    g = block_generator(master, cell["claim"], cell["index"], block)
    original = common.rng
    common.rng = lambda stage, *index: g          # one generator per block; restored below
    try:
        return _stats(cell, cell["block_size"])
    finally:
        common.rng = original


def _stats(c: dict, N: int) -> dict:
    claim = c["claim"]
    if claim == "C5-A":
        from autotrader.research_dev.phase1c5 import alpha
        r = alpha.run_cell(c["resid"], c["design"], c["n"], N)
        e = r["candidates"]["EWC_T"]["effects"]
        return {"N": N, "cpu": r["cpu"], "effects": {k: {m: v[m]["count"] for m in ("reject", "cover2", "cover1")}
                                                     | {"refused": v["refused"]} for k, v in e.items()}}
    if claim == "C5-B1":
        from autotrader.research_dev.phase1c5 import multiplicity
        r = multiplicity.tail_cell(c["case"], N)
        return {"N": N, "cpu": r["cpu"], "estimands": {
            e: {"refused": v["refused"], "levels": {a: lv["count"] for a, lv in v["levels"].items()}}
            for e, v in r["estimands"].items()}}
    if claim == "C5-B2":
        from autotrader.research_dev.phase1c5 import multiplicity
        r = multiplicity.family_cell(c["K"], c["n"], c["rho"], c["pi1"], N, with_maxt=False)
        return {"N": N, "cpu": r["cpu"], "fdr": {p: r["procedures"][p]["fdr"] for p in ("BH_D2", "BY_D2")}}
    if claim == "C5-C":
        from autotrader.research_dev.phase1c5 import selection
        r = selection.selection_cell(c["K"], c["rho"], c["returns"], c["scenario"], N, with_maxt=False)
        h = r["HOLDOUT"]
        return {"N": N, "cpu": r["cpu"], "reject": h["reject"]["count"], "bias": h["bias"]}
    raise ValueError(claim)
