"""Dataset qualification evidence (schema phase3-dataset/1) and power/MDE arithmetic.

Records are built from local artifacts and are inputs for an independent reviewer to verify and pin
(`pathways.eligibility(..., trusted_evidence_sha256=...)`). Building a record never pins it.

  python -m autotrader.phase3.qualification --out ~/projects/astrid-research/qualification
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from scipy import stats

from autotrader.phase3 import pathways

# Pre-declared target effect for power: annualised Sharpe of the incremental (alpha) return.
TARGET_SHARPE = 1.0
POWER = .8
ALPHA = .05
SEARCH_BUDGETS = (1, 10, 61, 200, 1000)


def mde_sharpe(years_effective: float, tests: int = 1, power: float = POWER, alpha: float = ALPHA) -> float:
    """Annualised Sharpe detectable with `power`, one-sided, Bonferroni over `tests` (conservative vs BY/BH)."""
    return (stats.norm.isf(alpha / tests) + stats.norm.isf(1 - power)) / math.sqrt(years_effective)


def power_at(sharpe: float, years_effective: float, tests: int = 1, alpha: float = ALPHA) -> float:
    return float(stats.norm.sf(stats.norm.isf(alpha / tests) - sharpe * math.sqrt(years_effective)))


def required_years(sharpe: float, tests: int = 1, power: float = POWER, alpha: float = ALPHA) -> float:
    return ((stats.norm.isf(alpha / tests) + stats.norm.isf(1 - power)) / sharpe) ** 2


def mde_table() -> dict:
    spans = {"crypto daily 2021-2023 (3.0 y)": 3.0, "PC-M6-001 test window (1.75 y)": 637 / 365,
             "equities daily 2016-2023 (8 y, if acquired)": 8.0, "macro monthly 1990-2023 (34 y, if acquired)": 34.0}
    return {"target_sharpe": TARGET_SHARPE, "power": POWER, "alpha_one_sided": ALPHA,
            "note": "years are effective years (ESS/periods per year); Bonferroni is conservative relative to BY/BH",
            "mde_sharpe": {k: {str(m): round(mde_sharpe(y, m), 3) for m in SEARCH_BUDGETS} for k, y in spans.items()},
            "power_at_target": {k: {str(m): round(power_at(TARGET_SHARPE, y, m), 3) for m in SEARCH_BUDGETS} for k, y in spans.items()},
            "years_required_at_target": {str(m): round(required_years(TARGET_SHARPE, m), 2) for m in SEARCH_BUDGETS}}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def sha256_json(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def record(**kw) -> dict:
    return {"schema": "phase3-dataset/1", **kw}


def build(out: Path) -> dict:
    home = Path.home()
    snaps = home / "projects/astrid-research/snapshots"
    audit_p = home / "projects/astrid-research/results/audit/crypto_audit.json"
    audit = json.loads(audit_p.read_text())
    pub = Path("/var/lib/vibe-acq/published")
    permits = Path("/etc/vibe-acq/batches")
    spot_sha = "d60c81f13913f555c6c7291cf2ab34448d664d509c8dfe46374910c1bf8157d6"
    foc_sha = "3dc36b3c3d7665cff9bfee5d0ad57c56088fe4f689a712d25f0164a298285f87"
    ess = audit["spot_daily"]["equal_weight_market"]["information"]["n_eff"]
    years_eff = ess / 365
    spot_syms = sorted(audit["spot_daily"]["per_symbol"])
    req = math.ceil(required_years(TARGET_SHARPE, 1) * 365)
    common = {"use_class": "founder-only", "integrity_verified": True, "timestamps_verified": True,
              "instruments_verified": True, "procedures": ["EWC_T"]}
    recs = [
        record(batch="alpaca-crypto-2021-2023-b1", pathway="P-CRYPTO", snapshot_sha256=spot_sha,
               manifest_sha256=sha256_file(pub / "alpaca-crypto-2021-2023-b1/SHA256SUMS"),
               provenance_sha256=sha256_file(permits / "alpaca-crypto-2021-2023-b1.json"),
               coverage_sha256=sha256_file(snaps / spot_sha / "snapshot.json"),
               instrument_sha256=sha256_json(spot_syms),
               rights_sha256=sha256_json({"provider": "alpaca", "rights": "CONDITIONAL founder-only internal research"}),
               analysis_sha256=sha256_file(audit_p), observations=19059, **common,
               permitted_uses=["diagnostic"], partition="development",
               complete=False, point_in_time_verified=False, execution_feasible=False, coverage_verified=True,
               missing_fraction=None, approved_max_missing_fraction=None,
               effective_sample_size=round(ess), required_effective_sample_size=req,
               power=round(power_at(TARGET_SHARPE, years_eff), 3),
               reasons_not_qualified=["batch incomplete (hourly objects failed; daily category only)",
                                      "point-in-time validity of retrospective bars not independently verified",
                                      "execution feasibility fails for most alts at Alpaca venue liquidity",
                                      f"power {power_at(TARGET_SHARPE, years_eff):.2f} < 0.8 at target Sharpe {TARGET_SHARPE}",
                                      "universe hindsight-selected (survivorship)"]),
        record(batch="faironchain-prices-2019-2023-b1", pathway=None, snapshot_sha256=foc_sha,
               manifest_sha256=sha256_file(pub / "faironchain-prices-2019-2023-b1/manifest.json"),
               provenance_sha256=sha256_file(permits / "faironchain-prices-2019-2023-b1.json"),
               coverage_sha256=sha256_file(snaps / foc_sha / "snapshot.json"),
               instrument_sha256=sha256_json(sorted(audit["dex"]["pools"]) + sorted(audit["oracle"])),
               rights_sha256=sha256_json({"license": "CC BY-SA 4.0", "attribution": "FairOnChain Open Prices, Deep Mining Lab (HES-SO)"}),
               analysis_sha256=sha256_file(audit_p), observations=775066,
               **{**common, "use_class": "public"}, permitted_uses=["diagnostic"], partition="development",
               complete=True, point_in_time_verified=False, execution_feasible=False, coverage_verified=True,
               missing_fraction=None, approved_max_missing_fraction=None, effective_sample_size=None,
               required_effective_sample_size=None, power=None,
               reasons_not_qualified=["no pathway admits this dataset under spec v1.0",
                                      "no gas, MEV, failed-transaction or confirmation-delay evidence: executability unverifiable",
                                      "share-alike licence obligations on derived datasets"]),
    ]
    state = {"spec_registered": True, "audience": "founder-only", "dataset_evidence": recs}
    pinned_none = pathways.eligibility(state)
    digests = [pathways.evidence_digest(r) for r in recs]   # what a reviewer would pin after verification
    pinned_all = pathways.eligibility(state, trusted_evidence_sha256=frozenset(digests))
    doc = {"records": recs, "record_sha256": digests, "mde": mde_table(),
           "eligibility_if_unpinned": {k: v["development_discovery"] for k, v in pinned_none.items()},
           "eligibility_if_reviewer_pinned_as_is": {k: {"discovery": v["development_discovery"],
                                                        "diagnostics": v["development_diagnostics"]}
                                                    for k, v in pinned_all.items()}}
    out.mkdir(parents=True, exist_ok=True)
    (out / "dataset_evidence.json").write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n")
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    d = build(a.out)
    print(json.dumps({"if_unpinned": d["eligibility_if_unpinned"], "if_pinned": d["eligibility_if_reviewer_pinned_as_is"],
                      "power": [r["power"] for r in d["records"]], "mde": d["mde"]["mde_sharpe"]}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
