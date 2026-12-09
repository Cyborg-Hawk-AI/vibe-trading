# Phase 1B Batch 3 · Dataset provenance and session calendars

## Preparing a training snapshot

Place an independently prepared `research-manifest.<sleeve>.json` beside the
Parquet files in the snapshot directory. For example, a 15-minute snapshot uses
`<state>/data/<snapshot>__15m/research-manifest.equities.json`. Daily snapshots
use the base directory name without an interval suffix. The manifest symbol set
must equal the configured sleeve universe for that interval. Parquet files are
named `<symbol>.parquet`. Multiple sleeve manifests can share a directory, but
any shared file must satisfy each manifest that references it.

Version 1 requires these fields. The executable schema is
`autotrader.dataset_manifest.DatasetManifest`.

| Fields | Contract |
| --- | --- |
| `version` | Integer `1`. |
| `source`, `vendor`, `ingested_at` | Source system, data supplier and an ingestion timestamp with an explicit UTC offset. |
| `adjustment_policy`, `revision_policy`, `corporate_action_policy` | Document how each was handled, including any retrospective transformations. |
| `interval`, `timezone`, `timestamp_convention` | Daily `1D` uses timezone-naive session-date labels at midnight. Intraday `5m`, `15m`, `1H` and `4H` require timezone-aware bar-start labels in the named IANA timezone. Each intraday timestamp must fall on its session date in that timezone. |
| `calendar`, `calendar_version` | An exchange-calendars venue identifier such as `XNYS` or `XHKG`, or `24/7` for crypto, and the installed calendar version, currently `4.11.3`. |
| `required_symbols`, `coverage` | List the required symbols and give each an inclusive `start_date`, exclusive `end_date`, positive integer `min_bars`, `min_fraction` in (0, 1], and lowercase SHA-256 of the exact Parquet file as `sha256`. Coverage must fit entirely within training. |
| `duplicate_policy`, `missing_policy` | Duplicates are always rejected. Use `reject` to require the full expected grid, or `allow_within_coverage` to allow gaps within both the minimum count and fraction. Missing bars are never filled. |
| `classification`, `point_in_time_evidence` | Use `diagnostic` for synthetic, unverified, or retrospectively revised sources. `verified_point_in_time` requires an independently reviewed evidence reference, reviewer, and `reviewed_at` timestamp at or after ingestion. |

Intraday grids start at the scheduled regular-session open, restart after any
scheduled break, and count only full-width bars. Early closes shorten the grid.
A partially elapsed interval at the close or break is excluded. Overnight
intraday conventions that place a bar on a different local date from its session
label require separate support. Crypto sessions start at midnight UTC each
calendar day and end at the next midnight, including weekends and holidays.

Staging or prefetch may produce the older inventory `manifest.json`. Managed
training requires the separate, predeclared research manifest. Approve the
manifest before the run and retain the original manifest and files under
independent custody. The loader checks every declared date span and checks
Parquet timestamp bounds before reading its payload. It checks the file SHA-256
before decoding observations and checks completeness against the session grid.
It also rejects observations that the existing training sanitizer would discard.
The loader uses an in-memory copy of one Parquet file at a time so the bytes
decoded are the bytes hashed.

Optimizer inputs record the exact manifest digest, classification and timestamp
conventions alongside the fingerprints of the frames passed to evaluation.
Hashes establish identity against the predeclared copy. The reviewer attestation
is a provenance claim. It requires separate verification of vendor history,
publication times, revisions and corporate actions. Both classifications remain
subject to the same protected-data and order-routing restrictions. A local
operator who controls the files and the manifest can replace both, so retain a
separate approved copy. The footer check assumes trusted Parquet statistics and
stable snapshot custody.

## Review scope

This batch changes managed training and its diagnostic replay loader. Legacy
loaders remain available within their existing protected-date restrictions and
do not establish provenance. No changes are made to scoring windows, indicator
lead-in, forced exits, ranking policy, execution, promotion or holdout access.
The intentional broker-policy conflicts (78) and baseline failures (3) remain in
the existing regression backlog for contract reconciliation before integrated
approval.
