# Read-only live market data (class B)

- **Service:** `marketdata_live.recorder`.
- **Feed:** Kraken WebSocket v2 public (`wss://ws.kraken.com/v2`), no authentication.
- **Channels:** instrument, trade, ticker (bbo), book (depth 10, CRC32-verified), ohlc (1 minute).

The service has no order, account or withdrawal capability. Its outbound frames are limited to policy-approved `subscribe` and `ping`, and it imports no trading or broker code.

## Measured on the pilot host (2026-12-11, BTC/USD and ETH/USD)
- **Network:** about 6.8 MB of frames per minute, roughly 400 MB/h.
- **Storage (`--compact`):** about 1.6 MB per minute, roughly 96 MB/h or 2.3 GB/day.
- **Retention:** 30 days is about 70 GB.

## Install and operate (operator)
    sudo bash /opt/vibe-acq/current/src/ops/marketdata/install.sh
    sudo install -o root -g root -m 0644 <reviewed policy>.json /etc/vibe-md/policy.json
    sudo systemctl start vibe-md-kraken.service          # one bounded session (59 minutes)
    sudo systemctl enable --now vibe-md-kraken.timer     # continuous hourly sessions: only with owner authorization

## Limits and conditions
- **Network scope:** the service enforces its endpoint at the application level (policy and outbound guard). Kraken is served through anycast addresses, so the unit restricts address families but cannot pin IPs.
- **Clock:** latency is clock-corrected from ping/pong. The WSL clock was about 376 ms ahead despite NTP sync.
- **Licensing:** Kraken's Global Terms limit Content to "your own benefit". Written confirmation of storage and proprietary-research rights is pending, so the licence status is CONDITIONAL.
- **Not implemented:**
  - Historical backfill of trade gaps (gaps are detected and recorded for a later signed batch).
  - Failover to a second provider (none is authorised yet).
  - Alpaca, Databento and Bitstamp feeds: each needs credentials or a licence first.
