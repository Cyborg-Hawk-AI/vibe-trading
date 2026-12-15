"""Phase 3 pathway eligibility and priority (spec sections 2 and 11). Pure functions over recorded state."""
from __future__ import annotations

import re

PATHWAYS = {
    "P-EQ-XS": {"mechanisms": ["M1", "M2", "M3", "M4"], "use_class": "founder-only", "min_observations": 250_000,
                "datasets": ["databento-equities-b"], "procedures": ["EWC_T", "BH_D2"], "rank": 1},
    "P-EQ-LIQ": {"mechanisms": ["M7"], "use_class": "founder-only", "min_observations": 50_000,
                 "datasets": ["databento-equities-b", "alpaca-stocks-2016-2023-b"], "procedures": ["EWC_T"], "rank": 2},
    "P-MACRO": {"mechanisms": ["M5"], "use_class": "founder-only", "min_observations": 2_000,
                "datasets": ["treasury-par-1990-2023-b", "bls-macro-1990-2023-b", "bea-nipa-1990-2023-b",
                             "alpaca-stocks-2016-2023-b"], "procedures": ["EWC_T", "ALPHA_EWC_T"], "rank": 3},
    "P-CRYPTO": {"mechanisms": ["M6"], "use_class": "founder-only", "min_observations": 1_000,
                 "datasets": ["alpaca-crypto-2021-2023-b"], "procedures": ["EWC_T"], "rank": 4},
}
DEVELOPMENT_SUPPORTED = {"EWC_T", "ALPHA_EWC_T", "BH_D2", "BY_D2"}   # Phase 1C.4/1C.5 development results


def eligibility(state: dict) -> dict:
    """state: {"spec_registered": bool, "registered_datasets": {batch: observations},
               "custodian_designated": bool, "custody_gate_closed": bool, "confirmations_passed": set[str]}"""
    batches = state.get("registered_datasets", {})
    data = {}
    for batch, n in batches.items():          # families: "<name>-b" matches every batch generation <name>-bN
        family = batch[:batch.rindex("-b") + 2] if re.search(r"-b\d+$", batch) else batch
        data[family] = data.get(family, 0) + n
    out = {}
    for name, p in PATHWAYS.items():
        gaps = []
        if not state.get("spec_registered"):
            gaps.append("P3-SPEC: specification not registered")
        absent = [d for d in p["datasets"] if data.get(d, 0) <= 0]
        if absent:
            gaps.append("P3-DATA: not acquired/registered: " + ", ".join(absent))
        elif sum(data[d] for d in p["datasets"]) < p["min_observations"]:
            gaps.append(f"P3-DATA: fewer than {p['min_observations']} observations")
        unsupported = [m for m in p["procedures"] if m not in DEVELOPMENT_SUPPORTED]
        if unsupported:
            gaps.append("P3-QUAL: procedures not development-supported: " + ", ".join(unsupported))
        holdout = []
        if not state.get("custodian_designated"):
            holdout.append("independent custodian not designated")
        if not state.get("custody_gate_closed"):
            holdout.append("GATE-CUSTODY-001 open")
        unconfirmed = [m for m in p["procedures"] if m not in state.get("confirmations_passed", set())]
        if unconfirmed:
            holdout.append("confirmations not signed/passed: " + ", ".join(unconfirmed))
        out[name] = {"rank": p["rank"], "use_class": p["use_class"],
                     "development_discovery": "eligible" if not gaps else "closed",
                     "holdout_evaluation": "eligible" if not gaps and not holdout else "closed",
                     "gaps": gaps, "holdout_gaps": holdout}
    return out
