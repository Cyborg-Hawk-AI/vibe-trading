"""Phase 1C.5 development pre-registration (machine-readable).

Committed and pushed before any outcome below was computed. Development evidence only: dev seed,
no independent review, no qualification. Changing anything here after outcomes exist requires an
entry in results/deviations.json.
"""

from __future__ import annotations

import hashlib
import json

VERSION = "1C.5-dev.1"
SEED_RULE = "int(sha256('vibe-trading/phase1c5-dev/571627dc').hexdigest()[:15], 16)"
DEV_SEED = int(hashlib.sha256(b"vibe-trading/phase1c5-dev/571627dc").hexdigest()[:15], 16)
STAGE = {"alpha": 1, "tail": 2, "family": 3, "selection": 4, "eligibility": 5}

# Local development compute, separate from the signed Phase 1C.4 confirmation budget (not used here).
BUDGET = {"cpu_seconds": 5400, "stop_new_jobs_above": 4860, "usd": 0}

ALPHA = {
    "candidates": {
        "OLS_IID": "classical OLS intercept SE, normal critical values (baseline)",
        "HC0_N": "White heteroskedasticity-robust sandwich, normal critical values (baseline)",
        "NW_N": "sandwich influence, Bartlett L=floor(n^1/4), normal critical values (baseline; 1C.4 hac_normal)",
        "NW_FB": "sandwich influence, Bartlett S=ceil(1.3 sqrt n), fixed-b critical values (1C.4 stage-1 table)",
        "EWC_T": "sandwich influence, EWC nu=floor(0.4 n^(2/3)), Student-t(nu) critical values (primary)",
    },
    "residuals": ["iid", "ar_pos", "ma_neg", "garch"],
    "designs": {"base": "GARCH market + two factors correlated .3/-.2 with it (1C.4 E3)",
                "collinear": "as base, plus corr(f2, f3) = .9"},
    "n": [252, 1000], "N": 10_000, "effects_resid_sd": [0.0, 0.10, 0.15],
    "stress": ["omitted_factor", "beta_break", "t3_residuals"],
    "refusal_tests": ["missing_observation", "misaligned_timestamps", "rank_deficient", "too_short"],
}

TAIL = {"cases": ["iid", "ar_pos", "ar_neg", "arma_neg", "arma_pos", "ar2", "ma_pos", "ma_neg", "ar_t9", "garch"],
        "n": 252, "estimands": ["mean", "sharpe"], "N": 1_000_000, "levels": [5e-3, 1e-3, 2.5e-4, 5e-5]}

FAMILY = {
    "procedures": {"BONF_D2": "Bonferroni on D2 one-sided p-values", "HOLM_D2": "Holm step-down on D2 p-values",
                   "BH_D2": "Benjamini-Hochberg on D2 p-values (FDR)", "BY_D2": "Benjamini-Yekutieli on D2 p-values (FDR)",
                   "MAXT_MBB": "Romano-Wolf step-down max-t, joint moving-block resampling (common blocks across "
                               "strategies), block b=ceil(n^(1/3)), statistic and every resample studentized by the "
                               "matched non-overlapping block-sum variance, B=499"},
    "fwer_procedures": ["BONF_D2", "HOLM_D2", "MAXT_MBB"], "fdr_procedures": ["BH_D2", "BY_D2"],
    "K": [10, 50, 200, 1000], "rho": [0.0, 0.5, 0.9], "pi1": [0.0, 0.2], "delta": 0.30,
    "serial": "common and idiosyncratic components Gaussian AR(.3), unit marginal variance",
    "cells": {"n252": [10, 50, 200, 1000], "n1000": [10, 200]},
    "N": {"default": 2000, "K1000": 1000, "K1000_if_benchmark_over_600s_per_cell": 500},
}

SELECTION = {
    "protocols": {"NAIVE": "select max in-sample Sharpe on train, D2 test on the same train data",
                  "HOLDOUT": "select max in-sample Sharpe on train (504), embargo 10, single D2 test on untouched holdout (252)",
                  "HOLDOUT_REUSE5": "shortlist top 5 on train, pick best on holdout, D2 test on that holdout (reuse)",
                  "MAXT_FULL": "MAXT_MBB over all K on the full 766-observation sample, no holdout"},
    "K": [50, 200, 1000], "rho": [0.0, 0.5], "returns": ["ar_pos", "overlap5"],
    "scenarios": {"null": 0.0, "planted": 0.30}, "N": 2000, "train": 504, "embargo": 10, "holdout": 252,
}

ELIGIBILITY = {
    "screen": {
        "grid": "timestamps strictly increasing on a declared regular grid, no missing or non-finite values (no imputation)",
        "sample_size": "n in {252, 504, 1000} for qualified-scope D2; otherwise exploratory only",
        "persistence": "refuse if lag-1 autocorrelation of the influence series > .75 or Bartlett(L=ceil(sqrt n)) LRV / variance > 8",
        "lrv_stability": "refuse if the split-half EWC LRV ratio is outside the central 99% of F(nu_h, nu_h), nu_h = floor(0.4 (n/2)^(2/3))",
        "tails": "Hill tail index on |z|, k = ceil(sqrt n): refuse mean if < 2.2, refuse Sharpe if < 3.5",
        "power": "report the minimum detectable effect; label non-rejections underpowered when MDE > registered meaningful effect",
    },
    "in_scope": ["iid", "ar_pos", "ar_neg", "arma_neg", "arma_pos", "ar2", "ma_pos", "ma_neg", "ar_t9", "garch"],
    "out_of_scope": ["ar_p60", "ar_p90", "iid_t3", "ar_t5", "garch_persist", "garch_igarch", "iid_chisq4"],
    "n": [252, 1000], "estimands": ["mean", "sharpe"], "N": 4000,
}

CRITERIA = {
    "alpha": "development-supported if, in every in-scope cell (16), size, two-sided and one-sided coverage point "
             "estimates lie in the 1C.3 windows, refusals = 0, and none lies outside the confirmation-feasible windows "
             "[.0455,.0545]/[.9455,.9545] by more than 2 MC SE; stress cells reported, never gating",
    "tail": "tail-calibrated (development) at level a if, in every cell, the rejection rate point estimate <= 1.2a and "
            "the pointwise one-sided 95% Clopper-Pearson upper bound <= 2a",
    "family_fwer": "FWER point estimate <= .05 + 2 MC SE and one-sided 95% CP upper bound <= .06 in every cell",
    "family_fdr": "FDR point estimate <= .05 + 2 MC SE in every cell",
    "selection": "HOLDOUT complete-null rejection rate <= .05 + 2 MC SE in every cell and |mean holdout estimate - truth| "
                 "<= 2 MC SE; NAIVE and HOLDOUT_REUSE5 reported as failure demonstrations",
    "eligibility": "in-scope pass rate >= .90 in every in-scope cell; AR(.9) pass rate <= .10; post-screen D2 size in "
                   "[.04,.06] and coverage in [.935,.965] in every in-scope cell; post-screen pipeline size <= .07 among "
                   "passed datasets in every out-of-scope cell with pass rate >= .10 (else reported)",
    "classification": "development-supported only when its criterion holds; otherwise exploratory or failed. No family "
                      "becomes qualified without a locked confirmation, an independent seed and an independent reviewer.",
}


def digest() -> str:
    body = {k: v for k, v in globals().items() if k.isupper() and k != "DEV_SEED"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
