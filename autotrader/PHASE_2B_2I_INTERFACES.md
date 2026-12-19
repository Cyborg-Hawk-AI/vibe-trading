# Phase 2B–2I interfaces and dependencies

**Owner of the model library:** Yaz Barakat (parallel development). This document defines only the boundary
that the data and governance side guarantees and requires. No model is implemented here.

As of the checkpoint, neither Yaz's code nor the Phase 2B–2I acceptance criteria are on
`research-validation-v2`. When they land, their own criteria take precedence, and this contract is
adapted only where it conflicts.

## 1. What the library receives (provided, tested)
| Interface | Module | Guarantee |
|---|---|---|
| Verified historical read | `marketdata_live.reader.load_historical(dir, series, partitions, filters)` | Every file hash is checked before rows are returned. Classes A and E only. |
| Frozen experiment input | `autotrader.research_snapshot.load_snapshot(dir, registered_sha256, category)` | Class C, immutable. Refuses an unregistered or modified snapshot. Pre-2024 only. |
| Data compatibility | `autotrader.model_requirements.check(family, dataset)` | Fails closed: missing fields, history, instruments, calendar, liquidity, factors, survivorship or true OHLC. |
| Costs and capacity | `autotrader.economics.round_trip_cost / break_even / capacity / contract()` | Fees are verified. Spreads and impact are labelled assumptions. Refuses missing inputs. |
| Power and MDE | `autotrader.sufficiency_plan` | D2-consistent ν. Prospective only. |
| Registration | `autotrader.research_registration.register_plan / verify_registration` | Digest-bound and pre-2024 window. `max_evaluations` is the search budget. |
| Inference gate | `autotrader.research_dev.phase1c5.governance.request_validation` | Returns `refused` or `exploratory`. Nothing is `qualified`. |
| Search accounting | `autotrader.stats.multiplicity.family_declaration / search_history`, `Registry` journal budgets | Every evaluated candidate counts. |
| Chronological validation | `autotrader.stats.walkforward` (purged, refitting) | Development tool. Not qualified. |

## 2. What each model family must declare (required from the library)
For each model family:
1. **Fields, frequency, minimum history, instruments and calendar.** These must be at least the
   `model_requirements.MATRIX` entry, or the model ships its own `Requirement`.
2. **Availability rule.** The feature at `t` uses only data available at `t`, labels start at `t + 1`,
   and purge/embargo is at least the label horizon.
3. **Deterministic candidate identity.** Version, features, hyperparameters, snapshot SHA, target,
   training procedure, economics and seed, through `autotrader.candidate_identity`.
4. **Output.** Standardized diagnostic output: net-of-cost returns per period on the declared grid. A
   model never imputes or substitutes a field.
5. **Statistical method.** Name the registry `method_id` the model will be judged by
   (`phase1c5.governance.REGISTRY`).

## 3. Dependencies and gates
| Library work | Can start now (synthetic fixtures) | Needs acquired data | Needs qualification and custody |
|---|---|---|---|
| Feature engineering, AR/mean-reversion, volatility, covariance | yes | compatibility and diagnostics | inferential claims |
| Momentum/reversal, portfolio optimization (cross-sectional) | yes | **refused on the current-ticker universe** until a point-in-time universe with delistings exists | yes |
| Factor models / alpha | yes | factor data (French licence deferred) | ALPHA_EWC_T confirmation |
| Cointegration, regime models | yes | yes | no qualified procedure exists |
| ML and GA search | yes (synthetic only) | snapshot plus registered `max_evaluations` | HOLDOUT confirmation and an independent holdout (GATE-CUSTODY-001, a custodian) |
| Benchmarking/simulation | yes | yes | net-of-cost claims need measured spreads and impact |

## 4. Blocking items owned outside the library
- **Data:** acquisition (founder runbook).
- **Universe:** a point-in-time equity universe source (not in scope at $0).
- **Factors:** French factor licence.
- **Custody:** GATE-CUSTODY-001 was closed on 2026-12-15 (Codex `0e5d241`, independently reviewed). A holdout still needs a designated
  independent custodian.
- **Qualification:** Phase 1C.4 and 1C.5 confirmations (signatures).
