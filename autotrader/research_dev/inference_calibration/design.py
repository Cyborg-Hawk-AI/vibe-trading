"""Pre-declared design of study IC-1. Everything here is fixed before any cell is simulated."""
from __future__ import annotations

import hashlib
import json

SEED = 20261215
REPS = 10000
BOOT = 399
NS = (252, 637, 1095)          # one year; the PC-M6-001 test window; three years of daily crypto
POWER_TRUE_T = 2.5             # known-alpha alternative: alpha = 2.5 x Monte Carlo sd of alpha-hat in the same cell
DGPS = ("iid", "ar+.3", "ar+.6", "ar+.85", "ar+.95", "ar+.99", "ar-.3", "ar-.6", "garch", "t3", "garch_t5",
        "overlap5", "overlap20", "stale30", "irregular", "variance_break", "regime_vol", "beta_break")
CLASSES = {"benign": ("iid", "ar+.3", "ar-.3", "ar-.6", "garch", "t3", "garch_t5", "variance_break", "regime_vol",
                      "beta_break", "stale30", "irregular"),
           "moderate_dependence": ("ar+.6", "overlap5"),
           "strong_dependence": ("ar+.85", "overlap20"),
           "near_unit_root": ("ar+.95", "ar+.99")}
ESTIMATORS = ("OLS_IID", "NW_N", "NW_A", "PW_NW", "EWC_T", "EWC_Q12", "CBB", "SUBSAMPLE",
              "EWC_T|rho<=.5", "EWC_T|rho<=.7", "PW_NW|rho<=.7", "EWC_Q12|rho<=.7")
# Verdict per cell from 99% Clopper-Pearson intervals over REPS replications (windows as Phase 1C.5):
WINDOWS = {"size": (.04, .06), "coverage": (.935, .965)}
VERDICT_RULE = ("calibrated: size CI meets [.04,.06] and coverage CI meets [.935,.965]; "
                "conservative: size CI entirely < .04 and coverage CI entirely > .965 (or one calibrated, other conservative); "
                "invalid: size CI entirely > .06 or coverage CI entirely < .935; refused_majority: refusals > 50%")
SELECTION_RULE = ("Default procedure = among ESTIMATORS, those valid (calibrated or conservative or refused_majority) in "
                  "every cell of every class at every n; ties broken by highest median power over benign cells; "
                  "then fewer moving parts. A class in which the chosen procedure refuses a majority is DISQUALIFIED "
                  "for formal inference. Selection uses synthetic cells only, never empirical results.")


def cells() -> list[dict]:
    return [{"index": i, "dgp": d, "n": n} for i, (d, n) in enumerate((d, n) for d in DGPS for n in NS)]


def digest() -> str:
    body = {k: v for k, v in globals().items() if k.isupper()}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
