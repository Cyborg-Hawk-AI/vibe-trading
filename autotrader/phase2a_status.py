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
     "rights": "AUTHORIZED 2026-12-14 for founder-only internal research; not shared with Yaz until Alpaca confirms",
     "cost_usd": 0, "blocker": "founder operator session"},
    {"provider": "alpaca_crypto", "access": "keyless 200", "licence": "CONDITIONAL (same agreement)",
     "proposal": "alpaca-crypto-2021-2023-b1: 96 objects, 24 pairs, 1d + 1h",
     "rights": "AUTHORIZED 2026-12-14 for founder-only internal research; not shared until Alpaca confirms",
     "cost_usd": 0, "blocker": "founder operator session"},
    {"provider": "databento", "access": "key verified: 31 datasets; XNAS/XNYS/ARCX from 2018-05-01, EQUS.SUMMARY from 2024-07",
     "licence": "CONDITIONAL: terms page 404",
     "proposal": "AUTHORIZED 2026-12-14 (credits <= $125, $0 cash). Re-prioritised plan, free official quotes: XNAS "
                 "definitions quarterly $1.65, XNAS bbo-1m monthly cohort samples $1.73, XNAS/XNYS/ARCX ohlcv-1d "
                 "ALL_SYMBOLS 2018-05..2023 $52.96 (includes later-delisted names); total $56.34; cap $60; hourly "
                 "cohort bars dropped (overlap Alpaca)",
     "rights": "founder-only internal research until Databento confirms multi-user/commercial rights", "cost_usd": 0,
     "blocker": "founder enters the portal credit balance in the session (no balance API); operator session"},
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
        {"item": "2A.0.6 custody", "status": "snapshots implemented; independent custody NOT established; GATE-CUSTODY-001 open",
         "evidence": "research_snapshot (tests); custody section"},
        {"item": "2A.0.7 model integration", "status": "data-side matrix only",
         "evidence": "model_requirements; Phase 2B-2I library absent"},
        {"item": "2A governance", "status": "implemented, fail-closed",
         "evidence": "research_registration, phase1c5.governance.request_validation, registry search budgets"},
    ]


CUSTODY_GATE = {
    "id": "GATE-CUSTODY-001",
    "status": "OPEN on research-validation-v2; remediated locally by Codex, pending independent review and publication",
    "codex_remediation": {"commit": "9fc4c9afa31611b4d20f59771c6ddc22659bc555",
                          "finding": "test-environment mismatch (independently identified by Codex)",
                          "state": "not on the remote and absent from every local repository searched 2026-12-14; "
                                   "cannot be reviewed or integrated by this agent; pending publication by Codex",
                          "agent_action": "none: not duplicated; the failing test stays unchanged on this branch"},
    "codex_arena_fixture": {"commit": "89e77c16429ef34c8d0ce3bdcd2340c056da0bfe",
                            "state": "not on the remote and absent locally; unreviewed; isolated"},
    "test": "autotrader/tests/test_validation_custody.py::test_external_cli_returns_receipt_only",
    "observed": "receipt status 'denied': 'Frozen candidate executable or dependency context changed: environment'",
    "reproduced": "fails on e483645 and 419074d's parent; restored unchanged after 419074d had altered the test",
    "agent_diagnosis_unverified": "candidate_identity._RUNTIME_ENVIRONMENT (TZ, thread counts, AUTOTRADER_LLM_DISABLE) "
                                  "is frozen from the test process; the CLI subprocess receives only PATH and "
                                  "AUTOTRADER_LLM_DISABLE=1, so the contexts differ unless the parent matches. Passes "
                                  "14/14 when the parent runs with AUTOTRADER_LLM_DISABLE=1 and no thread variables.",
    "remediation_owner": "independent Codex remediation (not the implementation agent)",
    "blocks": ["Class D holdout custody", "independent validation releases", "any qualification relying on custody"],
}

ALPHA_MDE_RECORD = {
    "value_per_day": None, "value_annual_252": None, "corrected_from": "0.11%/day (handoff draft, superseded)",
    "method": "one-sided EWC t: MDE = (t_{nu,1-a} + t_{nu,power}) * sqrt(Omega/gamma0 / n) * sigma_e * sqrt(1 + theta'theta)",
    "assumptions": {"n": 1000, "nu": 40, "alpha_one_sided": 0.05, "power": 0.8, "residual_sd_daily": 0.01,
                    "residual_AR1": 0.1, "Omega_over_gamma0": (1 + 0.1) / (1 - 0.1),
                    "factor_sharpes_daily": [0.03, 0.01, 0.01],
                    "design": "HYPOTHETICAL three-factor design; no factor data acquired or registered"},
    "estimator_status": "ALPHA_EWC_T development-supported (Phase 1C.5), NOT qualified",
    "reproduce": "python -c \"from autotrader.sufficiency_plan import mde_alpha, lrv_ratio_ar1; "
                 "print(mde_alpha(1000, .01, (.03, .01, .01), lrv_ratio=lrv_ratio_ar1(.1)))\"",
    "test": "autotrader/tests/test_phase2a0.py::test_factor_alpha_mde_known_answer",
    "interpretation": "a design threshold for a future registered study; NOT evidence of alpha",
}

QUALIFICATION = [
    {"check": "research sufficiency", "result": "prospective only: equities/ETF daily marginal, crypto insufficient, "
     "factors sufficient (licence deferred); no empirical data", "qualified": False},
    {"check": "multiple-testing exposure", "result": "BH/BY development-supported to K=1000; FWER procedures not; "
     "registration max_evaluations and journal search budget enforced", "qualified": False},
    {"check": "leakage", "result": "pre-2024 boundary, snapshot identity and eligibility refusals tested on synthetic "
     "fixtures; custody gate GATE-CUSTODY-001 open", "qualified": False},
    {"check": "walk-forward validation", "result": "stats/walkforward.py implemented (purged, refitting); not run on "
     "real data (none acquired)", "qualified": False},
    {"check": "untouched holdouts", "result": "none exist: no independent custodian, custody gate open; all pre-2024 "
     "data will be development-visible", "qualified": False},
    {"check": "parameter stability", "result": "not evaluable without acquired data", "qualified": False},
    {"check": "net-of-cost profitability", "result": "not evaluable; only break-even requirements (economics) exist. "
     "No strategy has been evaluated", "qualified": False},
]

PHASES = [
    {"phase": "1C", "status": "development complete; NOT qualified", "evidence": "research_dev/PHASE_1C_CLOSEOUT.md",
     "blocker": "reviewer/owner signatures for the locked confirmations"},
    {"phase": "2A.0.1 acquisition", "status": "not started (0 observations)", "evidence": "acquisition section",
     "blocker": "founder operator session: sudo password + typed APPROVE per batch"},
    {"phase": "2A.0.2-2A.0.7", "status": "implemented, awaiting data", "evidence": "completion section",
     "blocker": "acquisition"},
    {"phase": "2A governance", "status": "implemented, fail-closed", "evidence": "phase1c5/governance.py, "
     "research_registration.py", "blocker": "GATE-CUSTODY-001 for holdout custody"},
    {"phase": "2B-2I model library", "status": "interfaces and dependencies documented; implementation not started "
     "here (Yaz's parallel work)", "evidence": "autotrader/PHASE_2B_2I_INTERFACES.md; model_inventory",
     "blocker": "Yaz's library and the phase acceptance criteria must be published to the repository"},
    {"phase": "founder provisioning", "status": "runbook ready", "evidence": "autotrader/FOUNDER_PROVISIONING_RUNBOOK.md",
     "blocker": "founder executes it in a trusted terminal"},
    {"phase": "post-acquisition workflow", "status": "ready (one command)", "evidence": "ops/acquisition/post-acquisition.sh",
     "blocker": "at least one published batch"},
]

MODEL_INVENTORY = {
    "genetic_optimization": "strategy_space.py (genome, mutate, crossover), optimize_loop.py (evolutionary search)",
    "benchmarking_simulation": "simulator.py (genome x sleeve), execution_evidence.py",
    "machine_learning": "edge_model.py (walk-forward logistic regression), quantum/kernel.py (benchmark only)",
    "causal_features": "edge_features.py, strategy_space.SignalEngine indicators",
    "walk_forward_and_selection": "stats/walkforward.py, stats/overfitting.py (PSR/DSR/PBO, diagnostics only)",
    "power_and_multiplicity": "stats/power.py, stats/multiplicity.py, sufficiency_plan.py",
    "portfolio_optimization": "quantum/qubo.py (capital allocation QUBO; exploratory)",
    "not_present": ["classical AR/ARIMA forecasts", "cointegration", "regime models", "covariance shrinkage",
                    "factor-model estimation library"],
    "note": "pre-existing platform code; not Phase 2B-2I deliverables and not empirically qualified",
}

PHASE_3_ENTRY = {
    "decision": "NOT ELIGIBLE; no Phase 3 work initiated",
    "evaluated": "2026-12-14",
    "requirements": [
        {"id": "P3-SPEC", "requirement": "canonical Phase 3 specification and acceptance criteria",
         "status": "absent from the repository; not invented here"},
        {"id": "P3-DATA", "requirement": "acquired, verified, registered empirical datasets",
         "status": "0 observations; founder provisioning session not yet run"},
        {"id": "P3-CUSTODY", "requirement": "GATE-CUSTODY-001 closed and an independent holdout custodian",
         "status": "open; Codex 9fc4c9a unavailable for review"},
        {"id": "P3-QUAL", "requirement": "qualified inference procedures (Phase 1C.4/1C.5 confirmations)",
         "status": "unsigned; nothing qualified"},
        {"id": "P3-RIGHTS", "requirement": "data rights for collaborative use",
         "status": "Alpaca/Databento founder-only; French unlicensed"},
    ],
    "partial_activities_eligible": "none with every individual prerequisite satisfied: each Phase 3 activity needs a "
                                   "specification and acquired data",
}

ENVIRONMENT_FINDINGS = [
    {"id": "ENV-FE-NODE26", "classification": "environment failure, not a defect",
     "finding": "frontend vitest: 40 failures under Node 26.14 because Node's built-in localStorage global shadows "
                "jsdom's; with NODE_OPTIONS=--no-experimental-webstorage all 277 pass; build passes"},
]

ROADMAP_ADDENDUM_001 = {
    "status": "future architectural requirements; NOT implemented in this phase",
    "document": "autotrader/MASTER_ROADMAP_ADDENDUM_001.md",
    "requirements": ["lower-frequency systematic strategies, not latency arbitrage",
                     "realistic spreads, slippage, fees, market impact and liquidity constraints",
                     "cloud execution resilience and independent risk controls",
                     "expansion to equities, futures, options, FX, fixed income and event markets incl. Kalshi sports",
                     "market-specific statistical, regulatory and execution qualification"],
}


def _test_results() -> dict | None:
    path = Path(__file__).resolve().parent / "PHASE_2_TEST_RESULTS.json"
    return json.loads(path.read_text()) if path.exists() else None


def _alpha_record() -> dict:
    a = ALPHA_MDE_RECORD["assumptions"]
    m = sufficiency_plan.mde_alpha(a["n"], a["residual_sd_daily"], tuple(a["factor_sharpes_daily"]),
                                   lrv_ratio=a["Omega_over_gamma0"], alpha=a["alpha_one_sided"], power=a["power"])
    return dict(ALPHA_MDE_RECORD, value_per_day=m, value_annual_252=m * 252,
                power_at_mde=sufficiency_plan.power_at(m / a["residual_sd_daily"], a["n"], lrv_ratio=a["Omega_over_gamma0"]))


def build() -> dict:
    ledger, cov = acquisition_ledger(), coverage()
    return {"generated": datetime.now(UTC).isoformat(timespec="seconds"), "phase": "2A.0-2A",
            "phase1c": "NOT closed; nothing qualified (autotrader/research_dev/PHASE_1C_CLOSEOUT.md)",
            "providers": PROVIDERS, "reconciliation": RECONCILIATION, "acquisition": ledger, "coverage": cov,
            "feasibility": sufficiency_plan.feasibility_matrix(), "economics": economics.contract(),
            "snapshots": research_snapshot.registry(SNAPSHOTS), "custody": custody(),
            "models": model_requirements.matrix_document(), "completion": completion(ledger, cov),
            "phases": PHASES, "custody_gate": CUSTODY_GATE, "factor_alpha_mde": _alpha_record(),
            "qualification": QUALIFICATION, "model_inventory": MODEL_INVENTORY,
            "roadmap_addendum_001": ROADMAP_ADDENDUM_001, "phase_3_entry": PHASE_3_ENTRY,
            "environment_findings": ENVIRONMENT_FINDINGS, "test_results": _test_results(),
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
