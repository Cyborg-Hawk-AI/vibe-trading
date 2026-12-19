# ASTRID: empirical research and alpha discovery report (public metadata edition, 2026-12-15)

This edition is restricted to code, counts, statuses and gate outcomes. Performance figures, audit statistics and the
full dossiers come from founder-only Alpaca data (spec §13; rights CONDITIONAL). They stay in the founder's local
research store, `~/projects/astrid-research/`:
- `results/PC-M6-001/results.json`, sha256 prefix b21f5bba43f4788f;
- `results/audit/crypto_audit.json`;
- `registry/alpha_registry.jsonl`, head c76d02c2d0a9317c;
- `REPORT_FULL.md`.

**Bottom line.** No alpha was found.
- All 61 pre-registered trials of the only eligible pathway (P-CRYPTO, mechanism M6) are EXPLORATORY_REJECTED.
- Nothing is promising, nothing goes to confirmation, and no holdout was touched.

## 1. Acquisition reconciliation and inventory
- **Remote divergence.** The founder's local commit 491c4da (`PHASE_2A_HISTORICAL_COVERAGE.json`, metadata only) was cherry-picked byte-identically as b8b6495 onto the remote head.
  - There was no force-push, and `main` is unchanged at f8e93e5.
  - Founder checkout: run `git pull --rebase origin research-validation-v2`. The duplicate patch drops automatically.
- **Published batches:**
  - faironchain-prices-2019-2023-b1: complete (20/20 objects); 775,066 observations (488,962 DEX swaps, 286,104 oracle rounds; 19 series).
  - alpaca-crypto-2021-2023-b1: partial (35 objects); 19,059 daily bars across 24 pairs. Daily data is complete; hourly failed (§3).
- **Failed, nothing published:** alpaca-stocks-2016-2023-b1 and databento-equities-b1.
- **Never approved:** treasury, BLS, BEA and SEC b1.
- **Frozen snapshots (local, content-addressed):**
  - spot daily: `d60c81f1…57d6`;
  - FairOnChain: `3dc36b3c…85f87`.

## 2. Databento costs
- No HTTP request reached Databento:
  - all 159 b1 attempts failed while building the credential header, before any connection (§3);
  - the second run made 0 attempts.
- Expected charge: **$0**.
- The provider-side ledger is in the root-only acquisition store, so it cannot be read here. **The founder must confirm on the Databento portal (billing/usage) that there is no usage on 2026-12-15** before any b2 approval.
- Budget controls are unchanged: $125 aggregate credit, $60 per session, $0 new cash. The b1 quoted plan of $56.34 was never spent.

## 3. Root causes and recovery (commit 18d9a41)
1. **Credential stripping (stocks b1, 3,300 failures; Databento b1, 159 failures).**
   - Cause: `run-batch.sh` launched the worker under `env -i`, which removed the `CREDENTIALS_DIRECTORY` set by systemd `LoadCredential`.
   - This was reproduced with real user units.
   - Fix: a `/bin/sh` shim re-exports only that variable into the clean environment. It is tested with real `systemd-run`, including a check that other variables still do not leak.
   - "Nothing to promote" was the symptom: the retry budget was exhausted and no object was complete.
2. **Alpaca crypto hourly "paginated or malformed" (122 failures).**
   - Cause: a symbol-year hourly request returns about 167 bars plus a next-page token, so the single-page contract refused it.
   - Fix: crypto b2 uses 7-day hourly windows (3,768 objects, each one page). The adapter check is tested.
3. **Retry budgets for b1 are exhausted.** That needs new IDs: stocks b2 (daily only), crypto b2 (hourly), databento b2. The approval order is updated.
4. **Post-acquisition stopped at step 1** because the push was refused when the remote had moved. Steps 2–5 never ran. After the founder rebases, rerun `post-acquisition.sh`.

## 4. Data quality, power and effective sample size (aggregate only)
The audit tool is `phase3.crypto_audit`. It covers:
- coverage, gaps and duplicates;
- OHLC consistency;
- mid-quote (zero-trade) bars;
- extremes, distributions and autocorrelation;
- effective sample size;
- cross-asset correlation;
- stablecoin depegs;
- oracle cadence and staleness;
- DEX pool depth, slippage, concentration and quality flags;
- oracle-vs-DEX and Alpaca-vs-Chainlink deviations.

No forward-filling was used.

Qualitative findings:
- **Spot (19,059 bars).** No duplicate keys and no inconsistent OHLC.
  - Several pairs start late, end early (likely delisting) or have a long gap.
  - Cross-asset correlation is high, so the panel carries far fewer independent observations than its row count suggests: roughly one market factor over about 1,000 days.
  - Venue (Alpaca) dollar volume is tiny for most alts. The universe is a hindsight-selected 2026 list, so survivorship bias is present.
- **Oracle (7 feeds).** Stablecoin feeds use a 24-hour heartbeat. Some feeds have multi-week update gaps, flagged as staleness.
- **DEX (12 pools).** Most stable-quoted pools are shallow; slippage at $10k is prohibitive except in UNI/USDC. Quality flags are frequent in several pools. Oracle-vs-DEX deviations are not executable evidence: gas, MEV, failed transactions and confirmation delay are not modelled.
- **Power.** The registered test window is 637 days. The detectable daily mean at family-level multiplicity is large relative to plausible trend premia. The study is underpowered for small effects; a non-rejection would not have been strong evidence either.

## 5. Eligibility (spec v1.0, unchanged)
| Pathway / dataset | Status |
|---|---|
| P-CRYPTO stage D, M6, alpaca-crypto daily | OPEN: spec registered, snapshot frozen, more than the 1,000-observation minimum, EWC_T supported, founder-only audience |
| Other crypto families (B–F) | CLOSED until Addendum 001 (draft, §A5) is approved |
| FairOnChain | DEVELOPMENT_DIAGNOSTIC_ONLY |
| Equities, macro | CLOSED: no data (acquisition failed or not approved) |
| Stage H (holdout) | CLOSED: no custodian, no prospective holdout, 1C.4/1C.5 confirmations unsigned |

## 6. Hypothesis inventory
- **PC-M6-001:** 60 configurations plus a walk-forward selection, so 61 counted trials.
  - Grid: signal (tsmom, sma, donchian) × lookback (10, 20, 40, 80, 160) × vol target (none, 50%) × rebalance (1, 7 days).
  - Registered before outcomes in 3b82369: `autotrader/phase3/registrations/PC-M6-001.json`.
- **Families B–F:** UNTESTED (Addendum 001 §A5).

## 7. Experiments
- One registered run: 61 trials, 252 CPU-seconds, 246 MB RAM peak, $0, local only.
- Deviation D1 (3822d74) fixed an implementation overflow. It was found and fixed before any outcome was computed or viewed, and the registration is unchanged.
- Baselines computed: passive equal-weight, BTC buy-and-hold, cash, and 5-day reversal.

## 8. Leaderboard (statuses; values local)
| Status | Count |
|---|---|
| EXPLORATORY_REJECTED | 61 |
| EXPLORATORY_PROMISING, CONFIRMATION_PENDING, HOLDOUT_PENDING, INDEPENDENTLY_VALIDATED | 0 |

Every trial failed C1, C2, C3, C4, C6a, C7a, C7b, C9 and C10. Most also failed C8a and/or C8b.

The full public view is in `autotrader/phase3/registrations/ALPHA_REGISTRY_PUBLIC.json`.

## 9. Significance
After Benjamini–Yekutieli correction over 61 tests, no trial is significant on either:
- the EWC_T mean test;
- the EWC_T Jensen alpha against passive crypto.

The deflated Sharpe ratio is near zero for every trial. PBO is low, which here means a consistent ranking of losing configurations rather than overfitting.

## 10. Versus passive
- No configuration shows positive net alpha against equal-weight passive crypto.
- **Correction to an earlier draft line:** 15 of the 60 configurations do exceed a gross annualised Sharpe of 0.5. 13 of them rebalance daily.
  - Their net results are strongly negative.
  - Their rejection on C1 and C2 therefore rests on the registered cost model: taker fee plus half-spread plus square-root impact, sized on Alpaca-venue volume at a $100,000 reference AUM, with impact capped at 100% of the traded notional.
  - Venue volume for most alts is tiny, so this model is severe. It describes trading on Alpaca, not the global market.
- The gross figures are also not evidence of skill:
  - the best gross Sharpe among 61 correlated trials over 637 days is within the range expected from noise (the standard error of an annualised Sharpe is about 0.76 here);
  - the gross figures were not a registered test.

## 11. Future directions (each needs registration before evaluation; trials count cumulatively against the family)
- **PC-M6-002 (M6, allowed under v1.0):** a liquidity-screened universe of majors and liquid alts by registered ADV, with sizing capped by participation.
  - It must count PC-M6-001's 61 trials in its multiplicity and DSR.
  - It tests whether the gross trend effect survives realistic liquidity, not whether it exists. Its expectation is low.
- Hourly data from crypto b2, but only after Addendum 001 §A1 is decided.
- Families B–F: after Addendum 001 is approved. The audit makes D (DEX/oracle) the least likely to be executable.

## 12. Onboarding
`autotrader/REVIEWER_CUSTODIAN_ONBOARDING.md` is unchanged.
- The 1C.5 runner is validated: 12 tests, digests unchanged, 5,972 CPU-s projected.
- The 9,000 CPU-s budget proposal is prepared and **unsigned**.

## 13. Founder actions (founder-only; agents never sign or enter secrets)
1. Check the Databento portal: confirm no usage on 2026-12-15 and the remaining credit.
2. In `~/projects/vibe-trading-phase2a`, run `git pull --rebase origin research-validation-v2`.
3. Run `INCLUDE_CONDITIONAL=databento bash ops/acquisition/operator-session.sh`. This creates a new release and preflight.
   - Enter the verified credit figure.
   - Type the approvals for treasury-par b2, bls b1, bea b1, sec-fsds b1, alpaca-stocks b2, alpaca-crypto b2 and databento-equities b2.
4. Run `bash ops/acquisition/post-acquisition.sh`.
5. Decide Addendum 001: §A1 option, §A2 MVDC, §A3 priority, §A5 families.
6. Hold the reviewer and custodian signing sessions (onboarding package).

## 14. Compute and experiment counts
| Item | Value |
|---|---|
| Registered trials | 61 |
| Unregistered | 0 |
| Holdout accesses | 0 |
| Confirmation runs | 0 |
| CPU (evaluation) | about 253 s |
| CPU (audit) | about 5 s |
| CPU (tests) | about 4 min |
| Workers | 1 |
| Cloud | none |
| Spend | $0 |

## 15. Published SHA
See the handoff (§15 of `PHASE_2_HANDOFF.md`) and the closing commit of this publication.
