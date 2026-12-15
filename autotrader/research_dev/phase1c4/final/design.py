"""Locked design constants for the Phase 1C.4 confirmation: matrix, seeds, budgets."""

from __future__ import annotations

import hashlib
import json

from autotrader.research_dev.phase1c4.final.kernel import BLOCK, SEED_STAGE, SUB_BATCH  # noqa: F401
from autotrader.stats.confirmation_1c3 import matrix as frozen_1c3_matrix

CORE_REPLICATIONS = 200_000
STRESS_REPLICATIONS = 10_000

STRESS_CASES = ("ar_p60", "ar_p90", "garch_persist", "ar_t5", "iid_t3")
STRESS_SIZES = (252, 1000)

# Proposed resource authorization (owner must sign; the runner enforces whatever is signed, never more).
PROPOSED_BUDGET = {"cpu_seconds": 4200, "ram_mib": 512, "storage_mib": 100, "usd": 0, "workers": 3}


def core_cells() -> list[dict]:
    """The 360 gating cells: identical to the frozen 1C.3 lock except replications."""
    cells = []
    for spec in frozen_1c3_matrix():
        spec = dict(spec)
        spec["replications"] = CORE_REPLICATIONS
        spec["role"] = "core"
        cells.append(spec)
    return cells


def stress_cells() -> list[dict]:
    cells = []
    for case in STRESS_CASES:
        for n in STRESS_SIZES:
            for estimand in ("mean", "sharpe"):
                cells.append({"case": case, "n": n, "estimand": estimand, "null": 0.0, "effect": 0.0,
                              "replications": STRESS_REPLICATIONS, "role": "stress"})
    return cells


def all_cells() -> list[dict]:
    return core_cells() + stress_cells()


def total_trials() -> int:
    return sum(c["replications"] for c in all_cells())


def matrix_digest() -> str:
    return hashlib.sha256(json.dumps(all_cells(), sort_keys=True).encode()).hexdigest()

