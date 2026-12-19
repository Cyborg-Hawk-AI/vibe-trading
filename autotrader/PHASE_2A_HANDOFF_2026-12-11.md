# Phase 2A end-of-day handoff (2026-12-11)

**State in one line:** acquisition infrastructure is implemented, tested and published, but **no historical observations have been acquired**. Acquisition needs the owner's sudo session and typed batch approvals, which have not yet run. **Total expenditure: $0.**

Branch `research-validation-v2`. The commit that adds this document is the checkpoint; verify it with `git ls-remote origin refs/heads/research-validation-v2`. Phase 1C.3 (520b8f0) is preserved as an ancestor and `main` is untouched.

## 1. Implemented infrastructure (published, not data)
| Component | Location |
|---|---|
| Signed, confined batch acquisition. Ed25519 permits, a root-only release and pinned runtime, a ledger, budgets, and resumable runs. | `autotrader/acquisition_batch.py`, `ops/acquisition/` |
| Adapters: Treasury, BLS, BEA NIPA, SEC Financial Statement Data Sets, Kenneth French, Alpaca stocks (SIP), Alpaca crypto, FairOnChain, Databento | `acquisition_batch.py` |
| Staged pre-2024 extracts for full-history sources (French, FairOnChain) and for BEA, whose responses echo the key | the `staged` adapters |
| Processing, routing into the historical tree, append, dedup and conflict refusal, plus the cumulative coverage and sufficiency report | `autotrader/acquisition_processing.py` |
| Verified readers | `marketdata_live/reader.py` (`load_historical`, `load_live`) |
| Read-only live Kraken recorder, bounded pilot only | `marketdata_live/`, `ops/marketdata/` |
| One-command operator session, integration and push | `ops/acquisition/operator-session.sh`, `integrate-published.sh` |
| Credentials: user-only persistence across restarts, root-only worker copies, systemd LoadCredential injection | `persist-credentials.sh`, `install-credentials.sh`, `run-batch.sh` |
| Downstream contract for Yaz | `autotrader/PHASE_2A_DATA_INTERFACES.md` |

**Corrections verified today:**
- **Combined disk check:** a shared filesystem needs 23 GiB; 950 GiB is free.
- **Renewed approvals:** they resume the same ledger, attempts and budgets, and a changed contract is refused (test).
- **Interrupted attempts:** these are recovered before a resume.
- **Valid approvals:** they are reused.
- **Failed push:** it is retried even when the report is unchanged. This was rehearsed against a local remote.
- **Credentials:** they reach the request only at run time and never appear in permits, stored bytes or errors (tests).
- **Tests:** 138 targeted tests pass.

## 2. Provider connectivity and entitlements
Checked from this machine with keyless or metadata probes. Credentialed checks run inside the operator session (`verify_providers.py`, which writes `~/projects/phase2a-acquisition-kit/provider-verification.json`). They have **not run yet**, because the keys exist only in the owner's terminal.

| Provider | Access | Licence | Batch |
|---|---|---|---|
| Treasury, BLS | Reachable | Public domain | Ready |
| SEC FSDS | Needs a declared contact (`SEC_CONTACT`) | Public | Ready (60 quarters, about 4.5 GB) |
| FairOnChain | Anonymous token | CC BY-SA 4.0 (credit required) | Ready (20 files, staged) |
| BEA | Key required, unverified | Public domain | Ready (6 NIPA tables) |
| Alpaca stocks and crypto | Key required for stocks (unverified); crypto keyless | CONDITIONAL: market-data agreement unread | Ready |
| Databento | Key required, unverified; costs quoted at build time | CONDITIONAL: terms page 404 | Built at run time under a signed cap of at most $100 |
| Kenneth French | Reachable | No licence stated | Deferred |
| Kaggle (both datasets), CoinLore, Binance, Bitstamp | — | Excluded | — |

## 3. Credential persistence
- `persist-credentials.sh` copies keys from the owner's shell to `~/.config/vibe-trading/credentials.env`, mode 600 in a 0700 directory. It survives restarts and is read only by `operator-session.sh`; it is never loaded into every shell.
- `install-credentials.sh` copies keys to `/etc/vibe-acq/credentials/*`, root-only (0600), for the worker.
- **Status:** not yet executed. Neither file exists on this machine.

## 4. Acquired data, coverage and sufficiency
- **Observations acquired: 0.** Coverage by asset class and frequency: none.
- `autotrader/PHASE_2A_HISTORICAL_COVERAGE.json` is produced automatically after the first integration.
- **Remaining deficiencies:**
  - Every target cohort is unfilled: 83 daily equities and 217 daily crypto instruments.
  - Even after the queued batches, equities will rest on Alpaca's survivorship-biased current tickers and on whatever Databento data fits $100.
  - Crypto history will be limited to Alpaca (from 2021) and on-chain prices.
  - Macro, rates and fundamentals are context data, not strategy returns.

Planned tree (`autotrader/state/data/historical/`, git-ignored; categories are created on first integration):

    fixed_income/treasury_yields/daily
    macroeconomics/{inflation,employment}/monthly   macroeconomics/productivity/quarterly
    macroeconomics/gdp/{quarterly}                  macroeconomics/consumption_income/{monthly}
    fundamentals/financial_statements/filings
    equities/{daily,hourly}   etfs/{daily,hourly}   us_listed_unclassified/{daily,hourly}
    crypto/spot_bars/{daily,hourly}   crypto/oracle_prices/rounds   crypto/dex_swaps/events
    factors/{market,style}_factors/{daily,monthly}   (deferred)

## 5. Access for Yaz
- **Reading:** use `load_historical("<root>/<asset_class>/<category>/<frequency>", series=…, partitions=…, filters=…)`. It verifies every file hash first. Examples are in `PHASE_2A_DATA_INTERFACES.md`.
- **Copying:** `rsync -a <owner-host>:~/projects/vibe-trading-phase2a/autotrader/state/data/historical/ ~/vibe-historical/`, then `export VIBE_HISTORICAL_ROOT=~/vibe-historical`.
- **Experiments:** freeze a class C snapshot rather than reading the live tree.

## 6. Commands to resume (owner, in the terminal where the four keys are set)
    cd ~/projects/vibe-trading-phase2a && git pull --ff-only origin research-validation-v2
    bash ops/acquisition/persist-credentials.sh          # once; keys then survive restarts
    export SEC_CONTACT='<your contact email>'
    bash ops/acquisition/operator-session.sh

It asks for sudo once, then for `APPROVE <batch>` per provider batch, in this order: Treasury, BLS, BEA, SEC, FairOnChain, Alpaca stocks, Alpaca crypto, Databento. The Databento quoted total is shown before approval. Acquisition then runs unattended for several hours.
- **Re-running is safe:** published batches are skipped, valid approvals are reused, and partially finished batches resume within their signed retry budgets.
- **Integration or push only:** `bash ops/acquisition/integrate-published.sh`.

## 7. Unfinished processes
None are running. No approvals, ledgers or partial downloads exist yet.

## 8. Blockers
1. **Owner operator session:** sudo and typed approvals. This is the only blocker for every eligible provider.
2. **Licensing confirmations:**
   - Alpaca's market-data agreement and Databento's terms, both covering storage and internal research.
   - Written permission for Kenneth French.
   - Kraken's §8 "own benefit" clause for continuous live recording.
3. **Independent review:** commits from a64d2d9 onward have been reviewed only by the implementation agent.

## 9. Recommended next assignment
Run the operator session, then do an independent review of the acquired datasets: coverage, gaps, venue separation and survivorship. Only after that, re-scope the equity and crypto cohorts to the data that actually exists. Do not start strategy research until the cohort deficiencies above are measured on real data.
