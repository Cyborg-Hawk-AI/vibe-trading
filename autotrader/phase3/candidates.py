"""Phase 3 S7 candidate registration gate (spec section 9). Fail-closed: missing evidence is 'incomplete'.
A pass makes a candidate *eligible for the independent holdout*; it never qualifies alpha by itself."""
from __future__ import annotations

import math
from numbers import Real

CRITERIA = {
    "C1": ("net_sharpe_annual", lambda v: v >= 0.5, "net annualised Sharpe >= 0.5"),
    "C2": ("stress_2x_net_sharpe", lambda v: v > 0, "net Sharpe > 0 under 2x friction"),
    "C3": ("fdr_adjusted_p", lambda v: v <= 0.05, "FDR-adjusted p <= 0.05 in the declared family"),
    "C4": ("dsr", lambda v: v >= 0.95, "deflated Sharpe ratio >= 0.95"),
    "C5": ("pbo", lambda v: v <= 0.20, "PBO <= 0.20"),
    "C6a": ("stability_retention", lambda v: v >= 0.5, "neighbour median retention >= 0.5"),
    "C6b": ("stability_sign_share", lambda v: v >= 0.8, "neighbour sign agreement >= 0.8"),
    "C7a": ("mc_sharpe_p05", lambda v: v > 0, "bootstrap 5th-percentile Sharpe > 0"),
    "C7b": ("mc_p_drawdown_gt_25", lambda v: v <= 0.05, "P(max drawdown > 25%) <= 0.05"),
    "C8a": ("regime_positive_share", lambda v: v >= 2 / 3, "positive net mean in >= 2/3 of regimes"),
    "C8b": ("regime_worst_t", lambda v: v >= -2, "no regime with t < -2"),
    "C9": ("capacity_usd", lambda v: v >= 100_000, "capacity >= $100,000 (base scenario)"),
}
INTEGRITY = ("gross_only", "holdout_accessed", "unregistered_configuration", "leakage_check_failed")
PROBABILITIES = {
    "fdr_adjusted_p", "dsr", "pbo", "stability_sign_share",
    "mc_p_drawdown_gt_25", "regime_positive_share",
}
USE_CLASSES = ("public", "collaborative", "founder-only")


def _finite_number(value):
    return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)


def evaluate(dossier: dict) -> dict:
    reasons, missing = [], []
    for flag in INTEGRITY:
        if flag not in dossier:
            missing.append(flag)
        elif dossier[flag] is not False:
            reasons.append(f"C11 integrity: {flag}")
    audience, use = dossier.get("audience"), dossier.get("data_use_class")
    if use not in USE_CLASSES or audience not in USE_CLASSES:
        missing.append("data_use_class/audience")
    elif USE_CLASSES.index(use) > USE_CLASSES.index(audience):
        reasons.append(f"C11 integrity: {use} data cannot be used for a {audience} audience")
    for cid, (key, ok, text) in CRITERIA.items():
        v = dossier.get(key)
        if v is None or (isinstance(v, float) and math.isnan(v)):
            missing.append(key)
        elif not _finite_number(v) or (key in PROBABILITIES and not 0 <= v <= 1):
            reasons.append(f"{cid} invalid metric: {key}")
        elif not ok(v):
            reasons.append(f"{cid} failed: {text} (observed {v})")
    hl, reb = dossier.get("half_life_periods"), dossier.get("rebalance_periods")
    if hl is None or reb is None:
        missing.append("half_life_periods/rebalance_periods")
    elif not _finite_number(hl) or not _finite_number(reb) or hl < 0 or reb <= 0:
        reasons.append("C10 invalid half-life or rebalance interval")
    elif hl < 2 * reb:
        reasons.append(f"C10 failed: half-life {hl} < 2 x rebalance interval {reb}")
    if reasons:
        decision = "reject"
    elif missing:
        decision = "incomplete"
    else:
        decision = "eligible_for_holdout"
    return {"decision": decision, "reasons": reasons, "missing": sorted(set(missing)),
            "note": "never a qualification: only the custodian holdout and reviewer decision can qualify"}
