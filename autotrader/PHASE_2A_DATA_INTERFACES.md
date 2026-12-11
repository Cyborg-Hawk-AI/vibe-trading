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

## Registration and reproducible access
```python
from marketdata_live.reader import load_historical, load_live
frame, meta = load_historical("<datasets>/treasury-par-1990-2023-b1", series=["UST_PAR_10_YR"])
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
