"""Frozen Phase 1C.5 confirmation matrix (PROTOCOL.md section 2). Pure data; no randomness."""
from __future__ import annotations

import hashlib
import json

from autotrader.research_dev.phase1c5 import prereg

# claim -> (stage id used in seeds, block size, blocks per cell)
CLAIMS = {
    "C5-A": (1, 10_000, 20),      # 200,000 replications per cell
    "C5-B1": (2, 200_000, 20),    # 4,000,000 per DGP (both estimands from the same draws)
    "C5-B2": (3, 100, 100),       # 10,000 per family cell, 100 independent batches for the FDR bound
    "C5-C": (4, 100, 100),        # 10,000 per selection cell, 100 independent batches for the bias bound
}
PROPOSED_BUDGET = {"cpu_seconds": 9000, "ram_mib": 1536, "storage_mib": 50, "workers": 3, "usd": 0}


def cells() -> list[dict]:
    out = []
    for r in prereg.ALPHA["residuals"]:
        for d in prereg.ALPHA["designs"]:
            for n in prereg.ALPHA["n"]:
                out.append({"claim": "C5-A", "resid": r, "design": d, "n": n})
    for case in prereg.TAIL["cases"]:
        out.append({"claim": "C5-B1", "case": case, "n": prereg.TAIL["n"]})
    for key, Ks in prereg.FAMILY["cells"].items():
        for K in Ks:
            for rho in prereg.FAMILY["rho"]:
                for pi1 in prereg.FAMILY["pi1"]:
                    out.append({"claim": "C5-B2", "K": K, "n": int(key[1:]), "rho": rho, "pi1": pi1})
    for K in prereg.SELECTION["K"]:
        for rho in prereg.SELECTION["rho"]:
            for kind in prereg.SELECTION["returns"]:
                for sc in prereg.SELECTION["scenarios"]:
                    out.append({"claim": "C5-C", "K": K, "rho": rho, "returns": kind, "scenario": sc})
    for i, c in enumerate(out):
        _, size, blocks = CLAIMS[c["claim"]]
        c.update(index=i, block_size=size, blocks=blocks, replications=size * blocks)
    return out


def counts() -> dict:
    cs = cells()
    return {k: sum(1 for c in cs if c["claim"] == k) for k in CLAIMS}


def total_replications() -> int:
    return sum(c["replications"] for c in cells())


def matrix_digest() -> str:
    return hashlib.sha256(json.dumps({"cells": cells(), "claims": CLAIMS, "prereg": prereg.digest()},
                                     sort_keys=True).encode()).hexdigest()
