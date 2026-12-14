"""Consolidated, machine-readable Phase 2A.0-2A status (one file instead of 18 redundant reports).

python -m autotrader.phase2a_status [--out autotrader/PHASE_2A_STATUS.json]

Acquisition and coverage sections are MEASURED from the acquisition host (/var/lib/vibe-acq/published) and the
historical tree; everything else is generated from the contracts in code. No secrets are read.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from autotrader import economics, model_requirements, research_snapshot, sufficiency_plan
from autotrader.acquisition_processing import default_root

PUBLISHED = Path("/var/lib/vibe-acq/published")
SNAPSHOTS = Path(__file__).resolve().parent / "state" / "snapshots"

# Measured 2026-12-14 from this machine with the developer-side, metadata-only checks
# (ops/acquisition/verify_providers.py, build_proposals.py with a $0 Databento cap). No key values recorded.
PROVIDERS = [
    {"provider": "us_treasury", "access": "reachable (HEAD/ETag)", "licence": "public domain (17 USC 105)",
     "proposal": "treasury-par-1990-2023-b1: 6 objects", "rights": "storage, internal research, multi-user: yes",
     "cost_usd": 0, "blocker": "owner operator session (sudo + APPROVE)"},
    {"provider": "us_bls", "access": "reachable", "licence": "public domain; cite BLS",
     "proposal": "bls-macro-1990-2023-b1: 4 objects, 15 series", "rights": "yes; v1 API 25 queries/day",
     "cost_usd": 0, "blocker": "owner operator session"},
    {"provider": "us_bea", "access": "key verified: GETDATASETLIST 200, NIPA available", "licence": "public domain",
     "proposal": "bea-nipa-1990-2023-b1: 6 tables", "rights": "yes", "cost_usd": 0, "blocker": "owner operator session"},
    {"provider": "us_sec", "access": "requires declared contact (SEC_CONTACT)", "licence": "public",
     "proposal": "sec-fsds-2009-2023-b1: not built (no contact declared)", "rights": "yes; 10 req/s",
     "cost_usd": 0, "blocker": "owner chooses a contact address for the SEC User-Agent"},
    {"provider": "faironchain", "access": "reachable (anonymous token)", "licence": "CC BY-SA 4.0",
     "proposal": "faironchain-prices-2019-2023-b1: 20 objects; 10 files (0.29-15.1 GB) deferred by per-object cap",
     "rights": "yes; adaptations shared must be CC BY-SA", "cost_usd": 0, "blocker": "owner operator session"},
    {"provider": "alpaca_stocks", "access": "key verified: historical SIP bar returned (200)",
     "licence": "CONDITIONAL: Market Data Master Services Agreement unreadable (PDF); storage/internal research unconfirmed",
     "proposal": "alpaca-stocks-2016-2023-b1: 1650 objects, 141 equities + 24 ETFs, 1d raw+all, 1h raw",
     "rights": "unconfirmed; do not share with Yaz until confirmed", "cost_usd": 0,
     "blocker": "owner operator session; owner accepts conditional licence or obtains Alpaca confirmation"},
    {"provider": "alpaca_crypto", "access": "keyless 200", "licence": "CONDITIONAL (same agreement)",
     "proposal": "alpaca-crypto-2021-2023-b1: 96 objects, 24 pairs, 1d + 1h", "rights": "unconfirmed", "cost_usd": 0,
     "blocker": "owner operator session; licence as above"},
    {"provider": "databento", "access": "key verified: 31 datasets; XNAS/XNYS/ARCX from 2018-05-01, EQUS.SUMMARY from 2024-07",
     "licence": "CONDITIONAL: terms page 404",
     "proposal": "DEFERRED (zero-spend guard). Free quotes for pre-2024 groups: XNAS 1d $19.46, XNAS 1h $4.32, "
                 "XNYS 1d $14.11, ARCX 1d $19.39 (total $57.28)",
     "rights": "unconfirmed", "cost_usd": 0,
     "blocker": "credit balance only visible in the portal; owner must confirm remaining credit >= cap"},
    {"provider": "french", "access": "reachable", "licence": "CONDITIONAL: no stated licence; written permission not obtained",
     "proposal": "french-factors-1926-2023-b1: 6 objects (built, excluded by default)", "rights": "no redistribution",
     "cost_usd": 0, "blocker": "owner decision INCLUDE_CONDITIONAL=french-factors"},
    {"provider": "kraken", "access": "live read-only recorder (pilot)", "licence": "Global ToS s.8 'only for your own benefit'; "
     "s.9 forbids making content available to third parties", "proposal": "continuous recording not enabled",
     "rights": "own use only; sharing with Yaz not permitted without Kraken confirmation", "cost_usd": 0,
     "blocker": "licence interpretation for continuous recording and multi-user access"},
]

RECONCILIATION = {
    "83": "number of scored DAILY MARKS in a two-symbol synthetic storage measurement (PHASE_1B_BATCH_5.md:59), "
          "not an instrument count",
    "217": "no source in the repository; not an instrument count",
    "planned_instruments": {"equities": 141, "etfs": 24, "crypto_pairs": 24},
    "universe_source": "autotrader.universe US_LIQUID + PENNY_LIQUID: current tickers (survivorship-biased)",
}


def acquisition_ledger() -> dict:
    batches = []
    if PUBLISHED.exists():
        for d in sorted(PUBLISHED.iterdir()):
            m = d / "manifest.json"
            if m.exists():
                doc = json.loads(m.read_text())
                batches.append({"batch_id": d.name, "objects": len(doc.get("objects", {})),
                                "status": doc.get("status", "published")})
    return {"host_store": str(PUBLISHED), "host_provisioned": PUBLISHED.exists(), "published_batches": batches,
            "raw_observations": 0 if not batches else None,
            "cash_expenditure_usd": 0, "credits_consumed_usd": 0}


def coverage() -> dict:
    root = default_root()
    if not root.exists():
        return {"root": "VIBE_HISTORICAL_ROOT or autotrader/state/data/historical", "exists": False, "observations": 0,
                "categories": {}}
    from autotrader.acquisition_processing import tree_report
    report = tree_report(root)
    report.pop("root", None)  # never publish an absolute local path
    observations = sum(c.get("observations", 0) for c in report.get("categories", {}).values())
    return {"exists": True, "observations": observations, **report}


def custody() -> dict:
    return {"software": "autotrader/validation_custody.py: signed protocols, single-grant releases, holdout seals, "
                        "receipt-only CLI (14 tests pass)",
            "established": False,
            "missing": ["an independent custodian (a person other than Jackie or any development agent)",
                        "a host or account the development agent cannot reach (separate credentials)",
                        "the custodian's Ed25519 authority key, generated by the custodian",
                        "a prospective holdout: data collected after designation under custodian control"],
            "rule": "observations already visible to development (all pre-2024 data acquired here) can never be "
                    "relabelled as untouched holdout"}


def completion(ledger: dict, cov: dict) -> list[dict]:
    acquired = bool(ledger["published_batches"]) and cov.get("observations", 0) > 0
    return [
        {"item": "2A.0.1 acquisition", "status": "complete" if acquired else "blocked",
         "evidence": "0 observations acquired; 7 eligible batches built and verified, unsigned",
         "blocker": None if acquired else "owner operator session (sudo password + typed APPROVE per batch)"},
        {"item": "2A.0.2 normalization", "status": "implemented, no data", "evidence": "acquisition_processing (tests)"},
        {"item": "2A.0.3 coverage and bias", "status": "blocked on data",
         "evidence": "universe is current-ticker only: survivorship-biased by construction (documented)"},
        {"item": "2A.0.4 sufficiency", "status": "prospective only", "evidence": "sufficiency_plan.feasibility_matrix"},
        {"item": "2A.0.5 economics", "status": "contract implemented; spreads/impact are assumptions",
         "evidence": "economics.contract (verified fees, assumed spreads)"},
        {"item": "2A.0.6 custody", "status": "snapshots implemented; independent custody NOT established",
         "evidence": "research_snapshot (tests); custody section"},
        {"item": "2A.0.7 model integration", "status": "data-side matrix only",
         "evidence": "model_requirements; Phase 2B-2I library absent"},
        {"item": "2A governance", "status": "implemented, fail-closed",
         "evidence": "research_registration, phase1c5.governance.request_validation, registry search budgets"},
    ]


def build() -> dict:
    ledger, cov = acquisition_ledger(), coverage()
    return {"generated": datetime.now(UTC).isoformat(timespec="seconds"), "phase": "2A.0-2A",
            "phase1c": "NOT closed; nothing qualified (autotrader/research_dev/PHASE_1C_CLOSEOUT.md)",
            "providers": PROVIDERS, "reconciliation": RECONCILIATION, "acquisition": ledger, "coverage": cov,
            "feasibility": sufficiency_plan.feasibility_matrix(), "economics": economics.contract(),
            "snapshots": research_snapshot.registry(SNAPSHOTS), "custody": custody(),
            "models": model_requirements.matrix_document(), "completion": completion(ledger, cov),
            "phase2a_closed": False}


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "PHASE_2A_STATUS.json")
    a = p.parse_args(argv)
    doc = build()
    a.out.write_text(json.dumps(doc, indent=1, sort_keys=False, default=str) + "\n")
    print(json.dumps({"out": str(a.out), "completion": [(c["item"], c["status"]) for c in doc["completion"]]}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
