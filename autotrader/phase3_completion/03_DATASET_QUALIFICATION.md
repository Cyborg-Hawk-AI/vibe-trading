# Verified dataset inventory and qualification matrix

The evidence records follow schema `phase3-dataset/1`. They are built by `autotrader/phase3/qualification.py` and
stored locally in `~/projects/astrid-research/qualification/dataset_evidence.json`. They are inputs for a reviewer
to verify and pin; building a record never pins it. Values derived from Alpaca data (ESS, audit statistics) stay
local. Booleans, counts and arithmetic are published here.

## Inventory (host `/var/lib/vibe-acq/published`, release `ce2cabe`)

| Batch | State | Objects | Observations | Snapshot (local) | Rights |
|---|---|---|---|---|---|
| faironchain-prices-2019-2023-b1 | published, complete | 20/20 | 775,066 (488,962 DEX swaps, 286,104 oracle rounds; 12 pools, 7 feeds) | `3dc36b3c…85f87` | CC BY-SA 4.0, attribution + share-alike |
| alpaca-crypto-2021-2023-b1 | published, **partial** | 35 complete (24 daily + 11 empty hourly); 122 failed attempts on hourly objects | 19,059 daily bars, 24 pairs | `d60c81f1…57d6` | CONDITIONAL, founder-only internal research |
| alpaca-stocks-2016-2023-b1 | failed, nothing published | 0 | 0 | none | founder-only |
| databento-equities-b1 | failed, nothing published | 0 | 0 | none | founder-only |
| treasury b2, bls b1, bea b1, sec-fsds b1 | not approved or not run | 0 | 0 | none | public |

**Qualified for formal Phase 3 discovery: 0 observations.** Observation counts alone do not qualify data. Reasons:
- the remediated gate requires reviewer-pinned evidence plus its own quality fields;
- no record exists for absent data;
- the two records that do exist fail on their own fields (below).

## Method-specific qualification matrix

✓ = established; ✗ = fails; ? = not verifiable from the available evidence; — = not applicable.

| Criterion | alpaca-crypto daily | FairOnChain oracle | FairOnChain DEX swaps |
|---|---|---|---|
| Cryptographic snapshot identity | ✓ | ✓ | ✓ |
| Instrument and venue coverage | ✓ (24 pairs; several late starts, early ends and gaps) | ✓ (7 feeds) | ✓ (12 pools) |
| Batch complete | ✗ (hourly objects failed) | ✓ | ✓ |
| Point-in-time validity | ? (retrospective bars; revision policy unverified) | ✓ (on-chain rounds carry their own timestamps; the reviewer must confirm) | ✓ (block-timestamped) |
| Missingness / duplicates | ✓ no duplicate keys; gaps recorded, never filled | ✓ no duplicate round ids; update gaps of up to weeks are flagged | ✓ no duplicate (tx, log) keys; quality flags frequent in several pools |
| Timestamp synchronisation | ✓ daily UTC; the Alpaca–Chainlink cross-check is consistent | ✓ | ✓; oracle age at swap time is measured |
| Corporate actions | — | — | — |
| Token identity and denomination | ✓ USD quotes; stablecoins excluded from strategy universes | ✓ USD feeds | ✓ base/quote consistent per pool; WETH/WBTC mapped |
| Survivorship / selection | ✗ hindsight-selected 2026 list | ✗ feeds chosen by data availability | ✗ pools chosen by data availability |
| Licensing scope | founder-only; never shared with Yaz | CC BY-SA (share-alike on derived data) | CC BY-SA |
| Dependence / ESS | ? the panel is far less informative than its row count (one dominant factor); local figure | — | — |
| Execution feasibility | ✗ for most alts at Alpaca-venue liquidity; majors plausible | ✗ no executable venue | ✗ no gas, MEV, failed-transaction or confirmation-delay evidence |
| Power at the target (Sharpe 1.0, single test) | ✗ 0.50 (needs ≥ 0.80) | — | — |

| Method | Permitted now | Permitted if reviewer pins as is |
|---|---|---|
| Data-quality audit (descriptive) | yes: qualification work | yes |
| Development diagnostics (P-CRYPTO) | no: unpinned | yes |
| Development discovery (any pathway) | no | no: incomplete, PIT unverified, infeasible, underpowered |
| Confirmation / holdout | no | no |
| DEX/oracle strategy research | no: outside spec v1.0 | no: needs an addendum and execution evidence |

## Power and minimum detectable effect under realistic search budgets

Annualised Sharpe of incremental return detectable with 80% power, one-sided 5%, Bonferroni (conservative vs
BY/BH), with effective years = ESS / periods per year:

| Data span | 1 test | 10 | 61 | 200 | 1,000 |
|---|---:|---:|---:|---:|---:|
| Crypto daily 2021–2023 (3.0 y) | 1.44 | 1.97 | 2.30 | 2.50 | 2.73 |
| PC-M6-001 test window (1.75 y) | 1.88 | 2.59 | 3.02 | 3.27 | 3.58 |
| Equities daily 2016–2023 (8 y, if acquired) | 0.88 | 1.21 | 1.41 | 1.53 | 1.67 |
| Macro monthly 1990–2023 (34 y, if acquired) | 0.43 | 0.59 | 0.68 | 0.74 | 0.81 |

Implications:
- **Crypto.** On the data we have, only a net Sharpe above about 1.4 could be detected even with a single
  pre-registered test, and above 2.3 at the PC-M6-001 budget. That is outside the range of credible persistent
  premia, so a non-rejection would have been uninformative and a rejection is weak evidence of absence.
- **Equities and macro.** The longer histories are the first route to adequately powered tests.

## Acquisition failures and billing reconciliation

Evidence: the acquisition ledger snapshot published with alpaca-crypto b1, worker logs and permits.

| Batch | Attempts | Received | Root cause | Status |
|---|---|---|---|---|
| alpaca-stocks b1 | 3,300 failed | 0 bytes | `env -i` stripped `CREDENTIALS_DIRECTORY` | fixed (`18d9a41`); retry budget exhausted → **b2** needs approval |
| alpaca-crypto b1 | 35 complete, 122 failed | 2.27 MB kept; 5.65 MB downloaded then refused | hourly symbol-year requests paginate | fixed (weekly windows); **b2** needs approval |
| databento b1 | 159 failed, then a 0-attempt rerun | no connection opened | same credential defect; failure occurs while building the header, before any request | fixed; **b2** needs approval |
| faironchain b1 | 20 complete | 62.5 MB | — | done |

**Databento consumption.** No HTTP request was constructed, so the expected charge is $0. The Databento attempt
rows live only in the root-only store, and the provider portal is the authority. **The founder must confirm on the
portal that there is zero usage on 2026-12-15 before approving b2.** The budget is unchanged: $125 aggregate credit
(subject to the actual balance), $60 per session, $0 cash. Alpaca market data is free: the refused 5.65 MB carried
no charge.

**Treasury, BLS, BEA, SEC.** These were never run; they wait on the founder's typed approvals. Treasury b1's
two-digit-year parser defect was fixed earlier (b2).
