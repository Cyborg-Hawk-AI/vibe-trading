# Phase 2A data interfaces for Phase 2B–2I

These interfaces are stable from schema version 1. Producers are `autotrader.acquisition_batch` and `autotrader.acquisition_processing` (historical data) and `marketdata_live.recorder` (live data). Consumers read only through `marketdata_live.reader`. Every read verifies SHA-256 entries in the producing manifest before returning any data.

## Data classifications
| Class | Meaning | Producer and location | May enter |
|---|---|---|---|
| A | Historical development data, signed batch, window before 2024-01-01 | `/var/lib/vibe-acq/published/<batch>` (raw, read-only); Parquet in `<datasets>/<batch>` | development and diagnostics |
| B | Continuously collected live observations | `/var/lib/vibe-md/<provider>/<session>` (or a pilot directory) | monitoring and engineering. Research only through a frozen snapshot (class C). Never presented as holdout. |
| C | Frozen research snapshot | Content-addressed copy of A or B files plus a manifest; experiments cite the snapshot SHA-256 | the experiment that registered it |
| D | Independently administered validation and prospective holdout | separate custodian, keys and infrastructure; not reachable from development | independent validation only |
| E | Diagnostic-only (revised macro and rates data, unverified availability) | as class A, with `eligibility = development_diagnostic_only` | descriptive context. Not a return sample and not qualification evidence. |

Live data never flows into a frozen experiment on its own. A new snapshot must be created and registered instead. Anything a development agent has seen is never treated as untouched holdout evidence.

## Shared historical tree (classes A and E)
All signed historical batches are routed by what the data is, never by vendor. Provider, batch, licence and limits are recorded in each category's `dataset.json` under `sources`.

    <root>/                                     default autotrader/state/data/historical (git-ignored); override with VIBE_HISTORICAL_ROOT
      fixed_income/treasury_yields/daily/        year=YYYY/part-0.parquet      UST_PAR_* par yields, percent
      macroeconomics/inflation/monthly/          year=YYYY/part-0.parquet      CPI (CU*), PPI (WPU*), import prices (EIU*)
      macroeconomics/employment/monthly/         year=YYYY/part-0.parquet      CPS (LN*), CES payrolls and earnings, JOLTS
      macroeconomics/productivity/quarterly/     year=YYYY/part-0.parquet      PRS*
      fundamentals/financial_statements/filings/ filed_quarter=YYYYqN/part-<object>.parquet   SEC primary-statement facts
      factors/market_factors/{daily,monthly}/    year=YYYY/part-0.parquet      FF3_/FF5_ MKT_RF and RF, percent
      factors/style_factors/{daily,monthly}/     year=YYYY/part-0.parquet      FF3_/FF5_ SMB HML RMW CMA, MOM_MOM, percent
      crypto/spot_bars/{daily,hourly}/           year=YYYY/part-<object>.parquet   CRYPTO_SPOT:<SYM>/USD@ALPACA OHLCV
      crypto/oracle_prices/rounds/               year=YYYY/part-<object>.parquet   ORACLE:<BASE>/<QUOTE>@CHAINLINK:<proxy>
      crypto/dex_swaps/events/                   year=YYYY/part-<object>.parquet   DEX_SWAP:<BASE>/<QUOTE>@<DEX>_<VER>:<pool>

More categories follow the same pattern (`<asset_class>/<category>/<frequency>/`). Planned paths, not yet populated:
- `equities/daily`, `etfs/daily`, `etfs/intraday_5m`
- `crypto/trades_quotes`
- `fundamentals/corporate_actions`

`python -m autotrader.acquisition_processing ... --integrate` appends a verified batch into this tree:
- Only touched partitions are rewritten.
- Exact repeats collapse, and conflicting values are refused rather than overwritten.
- Each source batch is recorded once, with `rows_offered` and `net_new`.

The tree is a working copy. An experiment must cite a frozen class C snapshot of the files it reads, by their SHA-256 hashes, and never the live tree.

**Price types are never merged.** Exchange bars, oracle answers and individual DEX swaps sit in separate categories, and every row carries its own `instrument_id`, venue or pool, and provider. Alpaca bars with `trades == 0` are mid-quote values, not trades. Factor files from different models stay separate even when a column name repeats (FF3 and FF5 `SMB` differ), and `FF3_MKT_RF` and `FF5_MKT_RF` are the same market series, so they are not independent evidence.

**Full-history sources** (French, FairOnChain): the confined worker keeps only rows before 2024-01-01. The published object is that extract (gzip CSV), so later rows never reach development storage.

## Instrument identity
- **Live crypto:** `CRYPTO_SPOT:<BASE>/<QUOTE>@<VENUE>`, for example `CRYPTO_SPOT:BTC/USD@KRAKEN`. The venue is always part of the identity. Prices from different venues or feeds are never merged. Derivatives will use a separate `CRYPTO_PERP:` or `CRYPTO_FUT:` namespace and separate datasets.
- **Treasury:** `UST_PAR_<TENOR>`, for example `UST_PAR_10_YR` (daily par yield in percent).
- **BLS:** the BLS series ID itself, for example `CUUR0000SA0`, with `period` set to `YYYY-Mnn`. M13 rows are annual averages and are kept separately.
- Equity identities will need a point-in-time security master with listing and delisting dates. **They are not defined yet**, because no equity source has been licensed.

## Schemas
**Historical observations** (Parquet, `year=YYYY/part-0.parquet`): `provider, batch_id, series, observation_date (UTC date), period, value (float64), object_id, raw_sha256`. The accompanying `dataset.json` holds:
- `batch_manifest_sha256` (link to the signed batch);
- per-file SHA-256, row counts and `quality` (grid coverage, missing, off-grid, non-finite);
- `sufficiency` (diagnostic only), `eligibility` and `limits`.

**Live observations** (one Parquet file per channel, schema_version 1). Common fields: `classification, provider, venue, feed, data_class, channel, message_type (snapshot|update), symbol, instrument_id, session, event_ts (exchange UTC, null when the provider gives none), receipt_ts_ns (local), sequence (trade_id where the provider has one), dedup_key, quality_flags`.
- **trade:** `price, qty, side, ord_type`.
- **ticker:** `bid, bid_qty, ask, ask_qty, last, volume, vwap, low, high, change, change_pct`.
- **book:** `levels` (JSON bids and asks) and `checksum`. Each update is checked against the provider's CRC32.
- **ohlc:** `interval_begin, interval_minutes, open, high, low, close, volume, vwap, trades, provider_timestamp`.

Prices and quantities are decimal strings exactly as published, never floats.

## Timestamp and availability semantics
- `event_ts` is the venue's timestamp. `receipt_ts_ns` is the local clock.
- The session manifest records `clock_offset`, estimated from ping/pong. Use `latency_clock_corrected`; raw receipt-minus-event values include the local clock error, which was about −376 ms on the pilot host.
- **Live data:** a value is available to a model at `receipt_ts_ns`, never at `event_ts`.
- **Historical classes A and E:** `availability_verified = false`. For Treasury and BLS, `observation_date` is a date label, not a publication time. Values are current revisions, not vintages.

## Quality flags and freshness
- **Trade flags:** `after_gap` marks a gap in trade_id sequence numbers, `late_sequence` and `out_of_order` mark late or reordered events. Duplicates are dropped and counted.
- **Session-level counts:** `trade_gaps`, `trade_ids_missing`, `book_checksum_ok/fail`, `event_stale_feed`, `event_outage`, `reconnects`, plus `freshness_seconds_at_end` per stream.
- **Historical quality:** missing and off-grid counts per series. The calendar grid used is weekday or monthly, not an exchange calendar.

**SEC facts** (`fundamentals/financial_statements/filings`): `adsh, cik, name, sic, form, fy, fp, fiscal_period_end, filed, accepted_utc, prevrpt, tag, version, ddate, qtrs, uom, segments, coreg, value, provider, batch_id, object_id, raw_sha256`.
- The key is `(adsh, tag, version, ddate, qtrs, uom, segments, coreg)`.
- A fact is available from `accepted_utc` (the SEC acceptance time converted from US Eastern), not from `ddate` or `fiscal_period_end`.
- Amended filings are separate submissions (`prevrpt` marks superseded reports).
- An empty `value` stays missing.
- Each filer is identified by its CIK, and filers that later stopped filing are included. Ticker mapping is not part of this dataset.

## Registration and reproducible access
```python
from marketdata_live.reader import load_historical, load_live
frame, meta = load_historical("<root>/fixed_income/treasury_yields/daily", series=["UST_PAR_10_YR"])
cpi, meta = load_historical("<root>/macroeconomics/inflation/monthly", series=["CUUR0000SA0"])
facts, meta = load_historical("<root>/fundamentals/financial_statements/filings",
                              partitions=["filed_quarter=2023q4"], filters=[("form", "==", "10-K")])
trades, meta = load_live("/var/lib/vibe-md/kraken/<session>", "trade")
```
- **Historical datasets:** register by `meta["batch_manifest_sha256"]` together with the `dataset.json` SHA-256.
- **Live data:** register by the session `manifest.json` SHA-256, or by a class C snapshot manifest.

Phase 2 registrations (`autotrader.research_registration`) must name the dataset identity they consume.

## Feature-generation boundaries
- Features may use only data timestamped at or before the decision time. For live data that means `receipt_ts_ns` with the clock offset applied.
- Bars must be derived reproducibly from trades or the finest stored resolution, never mixed across venues.
- No strategy thresholds, selection rules or alpha claims are part of these interfaces.
- Synthetic model development can continue independently against the same schemas.

## Class C snapshots (implemented 2026-12-14)
`autotrader/research_snapshot.py` freezes verified category files into
`<snapshots>/<snapshot_sha256>/files/...` and writes a `snapshot.json` manifest. The manifest records:
- files and their hashes;
- source dataset and batch hashes;
- instruments, period and observation count;
- eligibility, restrictions and transformation version;
- creation time.

Everything is read-only.

    python -m autotrader.research_snapshot freeze --root <historical root> --out <snapshots> \
        --category crypto/spot_bars/daily --partitions year=2021 year=2022 --purpose "<registered experiment>"
    python -m autotrader.research_snapshot verify <snapshots>/<sha>

Experiments register the snapshot SHA-256 and read with
`load_snapshot(dir, registered_sha256, category)`. Reads are refused for:
- an unregistered identity;
- an added, missing or edited file, or an edited manifest;
- an unknown category.

Freezing refuses post-2024 rows and any eligibility other than development.

Model families check data compatibility with `autotrader.model_requirements.check(family, dataset)`.
It fails closed: a model never substitutes missing fields. Cost assumptions come from
`autotrader.economics.contract()`. Fees there are verified; spreads and impact are labelled assumptions.

## Access for Yaz (outside GitHub)
Git carries code and documentation only. Observations stay in the historical tree on the acquisition host. No paid storage is used.
- **One-time copy or refresh** (read-only, over SSH, with any account the owner grants):
  `rsync -a --delete <owner-host>:<root>/ ~/vibe-historical/`, then `export VIBE_HISTORICAL_ROOT=~/vibe-historical`.
- **Integrity:** every read through `marketdata_live.reader` re-verifies SHA-256 entries against `dataset.json`, so a damaged or partial copy is refused.
- **Reproduction without a copy:** Yaz's own approver can sign the committed proposals (`ops/acquisition/build_proposals.py`), run the same batches and integrate them into a local tree. The tree is keyed by content, so results are identical.
