# Phase 3 research completion report (2026-12-15)

## Index of deliverables (`autotrader/phase3_completion/` unless noted)
| # | Deliverable | Location |
|---|---|---|
| 1 | Completion report | this file |
| 2 | Model-risk integration record | `02_MODEL_RISK_INTEGRATION.md` |
| 3 | Dataset inventory and qualification matrix | `03_DATASET_QUALIFICATION.md` |
| 4 | Acquisition failure and billing reconciliation | `03_DATASET_QUALIFICATION.md` § Acquisition |
| 5 | Inference calibration report | `05_INFERENCE_CALIBRATION.md`; addendum `../PHASE_3_SPEC_ADDENDUM_002.md` |
| 6 | Hypothesis inventory | `06_HYPOTHESIS_INVENTORY.json` (`phase3/hypothesis_inventory.py`) |
| 7 | Experiment ledger | `07_EXPERIMENT_LEDGER.json` |
| 8 | Alpha registry and leaderboard | `08_ALPHA_REGISTRY_AND_LEADERBOARD.md`, `../phase3/registrations/ALPHA_REGISTRY_PUBLIC.json` |
| 9 | Portfolio and capital efficiency | `09_PORTFOLIO_AND_CAPITAL_EFFICIENCY.md` |
| 10 | Rejected strategy archive | `10_REJECTED_ARCHIVE.md` |
| 11 | Research operating instructions | `11_RESEARCH_OPERATING_INSTRUCTIONS.md` |
| 12 | Reviewer and custodian onboarding | `../REVIEWER_CUSTODIAN_ONBOARDING.md` (updated for 1C.5-final.2) |
| 13 | Confirmation signing packages | `13_CONFIRMATION_SIGNING_PACKAGES.md` |
| 14 | Phase 4 readiness specification | `14_PHASE_4_READINESS.md`, `../phase4_readiness/` |
| 15 | Completion matrix | `15_COMPLETION_MATRIX.md` |
| 16 | Founder action checklist | `16_FOUNDER_ACTION_CHECKLIST.md` |

## Answers

**How much real data is actually qualified?**
- **None for formal discovery.** 794,125 observations are published: 775,066 from FairOnChain and 19,059 Alpaca
  crypto daily bars.
- The remediated intake requires reviewer-pinned evidence. None is pinned yet.
- Even as prepared, the records fail on their own fields:
  - **Crypto:** the batch is incomplete, point-in-time validity is unverified, alts are not executable at venue
    liquidity, and power at a Sharpe of 1.0 is 0.50.
  - **FairOnChain:** no pathway admits it, and there is no execution evidence.
- If pinned as-is, crypto would open for diagnostics only.

**What eligible experiments were executed?**
- One strategy family: PC-M6-001, 61 trials. It was authorized under the gate canonical at the time and is now
  diagnostic-only under the remediated gate.
- Two pre-declared synthetic calibration studies: IC-1 (648 estimator-cells) and IC-2 (756 pairs × cells).
- The Codex calibration reproduction, a 1C.5 runner rehearsal, and the data-quality audit.
- No strategy search ran on real data after the remediation. The gates are closed, and running such searches
  as "diagnostics" is prohibited.

**Did any strategy demonstrate promising net alpha?** No. All 61 were EXPLORATORY_REJECTED, and none had positive
net Sharpe.

**How much is attributable to systematic exposure?**
- Jensen alpha was registered on net returns only, against passive equal-weight crypto.
- Market betas ranged from 0.12 to 0.48 across the 61 trials.
- The net Jensen alpha point estimate was negative in all 61, and none was significant after Benjamini–Yekutieli
  correction.
- No gross-alpha test was registered, so no attribution of gross returns is claimed.
- Values are founder-only; they are in the local full report.

**Does the statistical evidence survive appropriate correction?**
- There was nothing to survive.
- Separately, the calibration work shows that the inference used then (synchronous EWC_T) is invalid for stale or
  strongly persistent series.
- The proposed default for future families is Dimson regression with prewhitened HAC, gated at ρ̂ ≤ .7
  (Addendum 002 §A, pending approval).

**Is the opportunity economically viable after realistic costs?**
- Weekly crypto rebalancing on Alpaca costs about 15% a year for majors and 26–240% for alts. A plausible gross
  trend edge cannot clear that.
- Monthly equity and ETF rebalancing costs under 1.3% a year, which is viable in principle, but those data are not
  acquired.

**Which candidates should be rejected?** All 61 PC-M6-001 trials (archived permanently).

**Which candidates warrant formal confirmation?** None.

**What is the actual state of Phase 3?**
- **Engineering:** essentially complete and tested, including the independent model-risk remediation.
- **Research execution:** one family, rejected.
- **Empirical qualification:** blocked on acquisition (founder approvals) and evidence pinning (reviewer).
- **Independent validation:** blocked on the custodian, the prospective holdout, and signed 1C.4/1C.5
  confirmations.
- See the completion matrix (item 15).

**Which exact actions remain for the founder and the independent reviewer?** See `16_FOUNDER_ACTION_CHECKLIST.md`.
- **Founder:** Databento portal check; checkout rebase; one operator session with seven typed approvals;
  post-acquisition; decisions on Addenda 001 and 002; the account fee plan.
- **Reviewer:** three signing sessions, including the 1C.5 ledger signature and dataset evidence pinning.
- **Custodian:** designation, keys and holdout collection.

**What prevents Phase 4 activation?**
- No INDEPENDENTLY_VALIDATED candidate.
- No founder or employer-compliance approval.
- The paper venue adapter is deliberately not built.
- The mock-only readiness core refuses every order until all three evidence digests exist.

## Integrity and compute
| Item | Value |
|---|---|
| Strategy trials | 61 registered, 0 unregistered |
| Holdout accesses | 0 |
| Confirmation runs | 0 |
| Signatures made by agents | 0 |
| Cash spend | $0 |
| New-computation CPU | ≈ 3,520 s (≈ 0.98 CPU-hours of the 8 authorized) |
| Peak memory | < 1 GiB (60% ceiling ≈ 4.7 GiB) |
| Cloud | none |

**Why so little of the budget was used.** The remediated gates and the power arithmetic make further real-data
search either unauthorized or uninformative. Spending the budget on it would not produce evidence.
