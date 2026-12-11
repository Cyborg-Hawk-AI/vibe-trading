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
| `interval`, `timezone`, `timestamp_convention` | Daily `1D` uses timezone-naive session-date labels at midnight. Intraday `5m`, `15m`, `1H` and `4H` use timezone-aware bar-start labels in the declared storage timezone. The separate exchange clock determines session dates. |
| `calendar`, `calendar_version` | An exchange-calendars venue identifier such as `XNYS` or `XHKG`, or `24/7` for crypto, and the installed calendar version, currently `4.11.3`. |
| `required_symbols`, `coverage` | List the required symbols and give each an inclusive `start_date`, exclusive `end_date`, positive integer `min_bars`, `min_fraction` in (0, 1], and lowercase SHA-256 of the exact Parquet file as `sha256`. Coverage must fit entirely within training. |
| `duplicate_policy`, `missing_policy` | Duplicates are always rejected. Use `reject` to require the full expected grid, or `allow_within_coverage` to allow gaps within both the minimum count and fraction. Missing bars are never filled. |
| `classification`, `point_in_time_evidence` | Use `diagnostic` for synthetic, unverified, or retrospectively revised sources. `verified_point_in_time` in a local manifest is a declaration. The independently pinned approval register determines effective status. |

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

## Verification addendum

The reviewed instrument catalog defines session routing independently of snapshot
manifests. US instruments use the common XNYS regular-session grid. Crypto uses
UTC 24/7. Unknown symbols, mixed calendars and mismatched venue or session
timezone declarations fail closed. The legacy manifest field `timezone`
describes storage. Intraday storage may use UTC or the mapped session timezone.
The optional `session_timezone` declares the separate exchange clock. Data are
converted to the exchange clock for the research engine.

Manifest fields for classification and reviewer information are operator
declarations. For independent approval, the review authority retains a register
containing `{"version":1,"approvals":[...]}`. Each entry gives
`manifest_sha256` of the exact manifest bytes, `purpose` (`training_manifest`
or `point_in_time`), `reviewer`, `reference` and timezone-aware `reviewed_at`.
Set `AUTOTRADER_APPROVAL_REGISTER` to the independently provisioned register
and `AUTOTRADER_APPROVAL_REGISTER_SHA256` to its independently retained digest
through trusted runtime configuration. Keep control of the pin and register
separate from dataset writers. This interface assumes trusted process
configuration and a trusted clock.

An exact-digest approval for the point-in-time purpose is required for verified
classification. Otherwise the dataset is diagnostic. A general training approval
only establishes preapproval. Authenticated approval records the review
authority's decision. Historical point-in-time availability depends on the
external evidence and review. Changing local files and updating the manifest
requires a new approval for the new digest.
