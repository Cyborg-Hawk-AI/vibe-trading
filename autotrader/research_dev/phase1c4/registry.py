"""Machine-readable pre-registration of the Phase 1C.4 development study.

Committed before any new simulation outcome was computed. Changing anything here after the
pre-registration commit is a protocol deviation and must be recorded in ``DEVIATIONS``.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np

HANDOFF_COMMIT = "76af6f9cac0947c1cee5f3c2c3be7d87a9e78732"
# Development seed: fixed by a public rule before outcomes, not chosen. NOT an independent seed.
DEV_SEED_RULE = f"int(sha256('vibe-trading/phase1c4-dev/{HANDOFF_COMMIT}').hexdigest()[:15], 16)"
DEV_SEED = int(hashlib.sha256(f"vibe-trading/phase1c4-dev/{HANDOFF_COMMIT}".encode()).hexdigest()[:15], 16)

STAGE_CODES = {"fixedb": 1, "stage2": 2, "stage4": 4, "stage5": 5, "alpha": 7, "selection": 8}
SAMPLE_SIZES = (252, 504, 1000)
SHARPE_NULLS = (0.0, 0.5 / np.sqrt(252))
EFFECTS = (0.0, 0.05, 0.10, 0.15)

WINDOWS = {"size": (0.04, 0.06), "coverage": (0.935, 0.965), "refused": (0.0, 0.005)}
# True rates that the 1C.3 simultaneous Clopper–Pearson rule at 35,000 trials can pass with
# reasonable probability (protocol 1C.3 nominal-count intervals). Used only to judge feasibility.
CONFIRMATION_FEASIBLE = {"size": (0.0455, 0.0545), "coverage": (0.9455, 0.9545)}

CRITERIA = {
    "metric_D": "D = max over in-scope cells of max(|size-.05|/.01, |cov2-.95|/.015, |cov1-.95|/.015); "
                "deviations are normalized by the acceptance half-widths",
    "stage3_eliminate_if_any_cell": {
        "size_above": "0.06 + 3*sqrt(.06*.94/N)", "size_below": "0.04 - 3*sqrt(.04*.96/N)",
        "cov2_outside": "[.935 - 3*sqrt(.05*.95/N), .965 + 3*sqrt(.05*.95/N)]",
        "refusal_above": 0.005,
        "mean_power_below": "oracle - .05 - 3*sqrt(.25/N) in Gaussian cells at effects .10, .15",
    },
    "stage3_survivors": "all non-eliminated candidates whose D is within 3 paired-bootstrap standard errors of "
                        "the smallest D (paired over shared datasets, 200 dataset-bootstrap draws, fixed seed); "
                        "differences inside Monte Carlo uncertainty never eliminate",
    "stage4_allocation_priority": [
        "non-bootstrap survivors: N=20,000 shared datasets per (DGP, n), mean and Sharpe size/coverage",
        "best-ranked (D, then CPU cost) bootstrap survivor for the mean: N=4,000 per (DGP, n)",
        "best-ranked bootstrap survivor for Sharpe: N=2,000 per (DGP, n, null)",
        "further bootstrap survivors at the same N while the CPU ledger allows",
    ],
    "development_supported": [
        "every in-scope cell: point size in [.04,.06], point cov2 and cov1 in [.935,.965], refusals <= .005",
        "every in-scope cell: the 99% Wilson interval of size meets [.0455,.0545] and that of cov2 meets "
        "[.9455,.9545] (consistent with passing a 35,000-trial simultaneous confirmation)",
        "mean only: Gaussian cells at effects .10/.15 point power >= oracle power - .05",
        "at least the N of the stage-4 allocation was achieved",
    ],
    "classification": {
        "failed": "eliminated at stage 3, or at stage 4 some cell's point estimate lies outside an acceptance "
                  "window by more than 3 Monte Carlo standard errors",
        "exploratory": "not failed and not development-supported (including insufficient precision)",
        "development-supported": "all development_supported conditions hold",
        "independently qualified": "never assigned by development; requires a reviewed, locked, independently "
                                   "seeded confirmation run",
    },
    "ranking_among_supported": ["D", "mean power over effect .10/.15 cells", "mean two-sided width", "CPU cost"],
    "no_oracle_selection": "DGP identity and true parameters score outcomes only; no candidate chooses its "
                           "parameters from them; candidate parameter rules depend on n only",
}

PLAN = {
    "stage2": {"mean_N": 400, "sharpe_N": 200, "chunk": 100, "candidates": "all",
               "non_bootstrap_N": 20_000, "sharpe_shifts": "effect 0 under both nulls"},
    "stage4": {"mean_bootstrap_N": 4000, "sharpe_bootstrap_N": 2000, "non_bootstrap_N": 20_000,
               "sharpe_power_N_bootstrap": 400, "sharpe_power_N_non_bootstrap": 4000,
               "sharpe_power_dgps": ["iid", "ar_pos", "garch", "ar_t9"]},
    "stage5": {"N": 1000, "n": [252, 1000], "estimands": ["mean", "sharpe@0"], "dgps": "STRESS (out of scope)"},
    "alpha": {"N": 2000, "n": [252, 504, 1000]},
    "selection": {"N": 2000},
}

BUDGET = {"cpu_seconds": 4 * 3600, "stop_new_jobs_above_seconds": int(3.6 * 3600),
          "stopping": "a job starts only if ledger CPU + its projected CPU <= stop threshold; otherwise the "
                      "study stops, completed chunks are preserved and the smallest remaining experiment is "
                      "reported. Criteria are never changed to fit the budget."}

DEVIATIONS: list[dict] = []


def registry() -> dict:
    from autotrader.research_dev.phase1c4 import DEV_VERSION
    from autotrader.research_dev.phase1c4.dgp import IN_SCOPE, STRESS
    from autotrader.research_dev.phase1c4.methods import CANDIDATES, RESAMPLES
    return {"version": DEV_VERSION, "dev_seed": DEV_SEED, "dev_seed_rule": DEV_SEED_RULE,
            "stage_codes": STAGE_CODES, "sample_sizes": SAMPLE_SIZES, "sharpe_nulls": list(SHARPE_NULLS),
            "effects": EFFECTS, "in_scope_dgps": IN_SCOPE, "stress_dgps": STRESS, "candidates": CANDIDATES,
            "resamples": RESAMPLES, "windows": WINDOWS, "confirmation_feasible": CONFIRMATION_FEASIBLE,
            "criteria": CRITERIA, "plan": PLAN, "budget": BUDGET, "deviations": DEVIATIONS}


def registry_digest() -> str:
    return hashlib.sha256(json.dumps(registry(), sort_keys=True, default=list).encode()).hexdigest()
