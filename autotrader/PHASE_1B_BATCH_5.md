# Phase 1B Batch 5 · Reconstructible return evidence

Every new managed experiment declares the required evidence schema before
dispatch. The registry stores artifacts in a sibling directory named
`<registry filename>.evidence`. Each artifact is canonical UTF-8 JSON,
compressed with gzip, and named `<sha256>.json.gz`. The digest covers the
decompressed bytes. Completed registry results bind the reference in both the
result projection and the corresponding hash-chained attempt outcome. Retried
and duplicate evaluations retain separate attempts, even when their evidence
bytes are identical. Historical experiments retain their existing records.

A completed artifact version 1 contains:

| Field | Contents |
| --- | --- |
| `cohort`, `grid` | Cohort specification and full chronological grid, including the lead-in boundary. Each row records its label, UTC open and completed-bar availability. Zero-complete-bar sessions are identified in the cohort. |
| `config`, `dataset`, `evaluation` | Evaluation configuration, manifest approval status and data fingerprints, genome and evaluation identity. Secrets are excluded from the evaluation configuration. |
| `initial_equity`, `engine`, `execution`, `bars_per_year` | Initial capital, engine model, slippage and financing conventions, mark-only terminal policy and diagnostic annualization. |
| `observations` | Exact scored net marked equity, cash, open-symbol mark prices, margin, gross and net realized P&L, unrealized P&L, cumulative fees and financing, plus two separately named return series. |
| `events` | Ordered entries, exits and financing events with scored bar and UTC timestamp. Each fill records direction, size, price, margin, fee, reference price and slippage cost. Exit records also carry gross realized P&L. Positions can be reconstructed at every observation from events and open-symbol marks. |

`period_return` is current equity divided by preceding equity minus one.
After a nonpositive preceding equity it is undefined and stored as null.
`initial_capital_normalized_pnl` is the equity change divided by the original
cohort capital. It is additive across observations. Gross realized P&L uses
executed prices, which already include slippage. Net realized P&L deducts
fees and signed financing once. The ledger reconciles net equity independently
from cash plus position margin and unrealized P&L, and from initial equity plus
net realized and unrealized P&L. Reconciliation uses relative tolerance
`1e-10` and absolute tolerance `1e-8` for accumulated floating-point arithmetic.
The evidence retains full floating-point values. The registry verifies exact
reconstructed ranking metrics and the offline serial and parallel runs produced
identical result and evidence digests.

An unsuccessful strategy that completes scoring retains the full observation
grid, even when flat or inactive. An evaluator that fails before returning a
completed series can commit a redacted failure record with no observations.
Dispatch, interruption, abandonment and retry remain represented by their
original journal events. No completed series is invented for unresolved work.

The Linux sidecar store stages and syncs gzip bytes, atomically installs by
digest and syncs the directory before the database commits. It requires a
local filesystem with file and directory sync and same-directory hard links.
Concurrent identical writes verify the existing object. A killed writer may
leave a staging file or an unreferenced complete object. Neither authorizes a
successful outcome. Keep the journal, all referenced evidence (including failed
attempts), and independently retained checkpoints together in backups. Do not
selectively prune evidence based on performance. No automatic deletion policy
is installed. Journal checkpoint export rereads and reconciles objects.
Leaderboard reads verify journal projections and references, while full
artifact verification takes place at commit and export.

Run `python -m autotrader.execution_evidence DIRECTORY SHA256` to verify a
completed gzip object and independently reconstruct windows, win rate, marked
drawdown, total return, Sharpe and ranking fitness. This verifies self-consistency
and journal binding. It does not re-run the executable against vendor data.
Executable identity binding and statistical calibration remain deferred.

Two-symbol synthetic measurements were 11,342 compressed bytes for 83 scored
daily marks and 481,412 bytes for 22,434 scored five-minute marks. At 10,000
distinct artifacts this is about 113 MB and 4.81 GB, respectively, before
registry and backups. More holdings or fills increase the budget. These are
measurements of synthetic workloads, not production upper bounds.

## Verification addendum

New runs use evidence version 2. Replay checks finite positive prices, quantities
and unleveraged margins, nonnegative transaction fees, available cash, close
before open, and open before mark-time financing. Configured capital, engine,
costs, calendar policy and annualization are checked before metrics can enter the
journal or a research consumer. Crypto signed funding is limited to the
supported fixed-rate settlement policy, including credits for shorts and
verification that due events were retained. Existing version 1 evidence stays
readable and completed evidence receives the economic checks. Historical failed
records are preserved and excluded from rankings.

Unscored computational failures expose null performance fields and cannot claim
a gate pass. A run that completed scoring retains a complete series even when it
produced no trades. Artifact verification now runs in journal projection
verification used by ranking, retries, candidate selection and export. This
trades read throughput for immediate detection of replaced or missing evidence.
Quoted reference prices are checked for consistency with the supported cost
model. Correspondence with historical vendor prices remains a separate claim.
