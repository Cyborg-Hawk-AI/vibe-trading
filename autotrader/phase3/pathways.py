"""Phase 3 pathway eligibility and priority (spec sections 2 and 11). Pure functions over recorded state."""
from __future__ import annotations

import hashlib
import json
import math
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


def evidence_digest(record: dict) -> str:
    return hashlib.sha256(json.dumps(
        record, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def _digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _finite(value, lower, upper):
    return type(value) in (int, float) and math.isfinite(value) and lower <= value <= upper


def _records(state, trusted_sha256):
    records = {}
    supplied = state.get("dataset_evidence", [])
    for item in supplied if isinstance(supplied, list) else []:
        try:
            if evidence_digest(item) not in trusted_sha256 or item["schema"] != "phase3-dataset/1":
                continue
            if not all(_digest(item.get(k)) for k in (
                "snapshot_sha256", "manifest_sha256", "provenance_sha256", "coverage_sha256",
                "instrument_sha256", "rights_sha256", "analysis_sha256",
            )):
                continue
            if not isinstance(item["batch"], str):
                continue
            if item["batch"] in records:
                raise RuntimeError("Duplicate dataset evidence for batch")
            records[item["batch"]] = item
        except (TypeError, KeyError, ValueError):
            continue
    return records.values()


def eligibility(state: dict, *, trusted_evidence_sha256=frozenset()) -> dict:
    """Assess externally reviewed snapshot records. Supply trust anchors outside state.

    Each anchor must come from independently retained approval of the exact canonical
    payload. This interface evaluates the approval's scope and numerical requirements.
    """
    records = _records(state, trusted_evidence_sha256)
    out = {}
    audience = state.get("audience")
    rights = ("public", "collaborative", "founder-only")
    for name, path in PATHWAYS.items():
        gaps = []
        if state.get("spec_registered") is not True:
            gaps.append("P3-SPEC: specification not registered")
        diagnostic = set()
        development = set()
        confirmation = set()
        for item in records:
            batch = item["batch"]
            if not isinstance(batch, str):
                continue
            family = re.sub(r"(?<=-b)\d+$", "", batch)
            if family not in path["datasets"] or item.get("pathway") != name:
                continue
            use = item.get("use_class")
            purposes = item.get("permitted_uses")
            if (use not in rights or audience not in rights or rights.index(use) > rights.index(audience)
                    or not isinstance(purposes, list) or item.get("integrity_verified") is not True
                    or item.get("timestamps_verified") is not True or item.get("instruments_verified") is not True):
                continue
            observations = item.get("observations")
            if type(observations) is not int or observations <= 0:
                continue
            if "diagnostic" in purposes:
                diagnostic.add(family)
            qualified = (
                item.get("complete") is True and item.get("point_in_time_verified") is True
                and item.get("execution_feasible") is True and item.get("coverage_verified") is True
                and _finite(item.get("missing_fraction"), 0, 1)
                and _finite(item.get("approved_max_missing_fraction"), 0, 1)
                and item["missing_fraction"] <= item["approved_max_missing_fraction"]
                and _finite(item.get("effective_sample_size"), 1, observations)
                and _finite(item.get("required_effective_sample_size"), 1, observations)
                and item["effective_sample_size"] >= item["required_effective_sample_size"]
                and _finite(item.get("power"), .8, 1)
                and isinstance(item.get("procedures"), list)
                and all(method in item["procedures"] for method in path["procedures"])
                and observations >= path["min_observations"]
            )
            if qualified and "development" in purposes and item.get("partition") == "development":
                development.add(family)
            if qualified and "confirmation" in purposes and item.get("partition") == "confirmation":
                confirmation.add(family)
        missing = set(path["datasets"]) - development
        if missing:
            gaps.append("P3-DATA: no qualified development snapshot for " + ", ".join(sorted(missing)))
        if any(m not in DEVELOPMENT_SUPPORTED for m in path["procedures"]):
            gaps.append("P3-QUAL: procedure lacks development support")
        out[name] = {
            "rank": path["rank"], "use_class": path["use_class"],
            "development_diagnostics": "eligible" if diagnostic and state.get("spec_registered") is True else "closed",
            "development_discovery": "eligible" if not gaps else "closed",
            "confirmation_dataset": "eligible" if (state.get("spec_registered") is True
                                                     and set(path["datasets"]) <= confirmation) else "closed",
            "holdout_evaluation": "closed", "gaps": gaps,
            "holdout_gaps": ["Requires independent signed protocol and custody release outside this intake gate"],
        }
    return out
