"""Kraken WebSocket v2 public market data: subscriptions and normalization.

Venue-specific (KRAKEN), real time, never consolidated with other venues.
Numbers are parsed as Decimal so book checksums use the exact published values.
"""
from __future__ import annotations

import json
import zlib
from datetime import datetime
from decimal import Decimal

from marketdata_live import SCHEMA_VERSION
from marketdata_live.policy import ProviderPolicy


def parse(frame: str):
    return json.loads(frame, parse_float=Decimal, parse_int=int)


def subscriptions(policy: ProviderPolicy) -> list[dict]:
    symbols = list(policy.instruments)
    out = []
    for i, channel in enumerate(policy.channels, start=1):
        params = {"channel": channel, "symbol": symbols, "snapshot": True}
        if channel == "book":
            params["depth"] = policy.book_depth
        elif channel == "ohlc":
            params["interval"] = policy.ohlc_interval_minutes
        elif channel == "ticker":
            params["event_trigger"] = "bbo"
        elif channel == "instrument":
            params = {"channel": "instrument", "snapshot": True}
        out.append({"method": "subscribe", "params": params, "req_id": i})
    # instrument first so precisions exist before the first book snapshot
    return sorted(out, key=lambda m: m["params"]["channel"] != "instrument")


def instrument_id(symbol: str) -> str:
    return f"CRYPTO_SPOT:{symbol}@KRAKEN"


def _ts(value) -> str | None:
    if value is None:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).isoformat()


def _num(value):
    return None if value is None else str(value)


def _fmt(value: Decimal, places: int) -> str:
    return format(value.quantize(Decimal(1).scaleb(-places)), "f").replace(".", "").lstrip("0") or "0"


class Book:
    """Local order book with Kraken's top-10 CRC32 checksum."""

    def __init__(self, depth: int, price_precision: int, qty_precision: int):
        self.depth, self.pp, self.qp = depth, price_precision, qty_precision
        self.bids: dict[Decimal, Decimal] = {}
        self.asks: dict[Decimal, Decimal] = {}

    def apply(self, side: dict, levels):
        for level in levels:
            price, qty = Decimal(str(level["price"])), Decimal(str(level["qty"]))
            if qty == 0:
                side.pop(price, None)
            else:
                side[price] = qty

    def update(self, data: dict, snapshot: bool):
        if snapshot:
            self.bids, self.asks = {}, {}
        self.apply(self.bids, data.get("bids", []))
        self.apply(self.asks, data.get("asks", []))
        for side, reverse in ((self.bids, True), (self.asks, False)):
            for price in sorted(side, reverse=reverse)[self.depth:]:
                del side[price]

    def checksum(self) -> int:
        text = "".join(_fmt(p, self.pp) + _fmt(q, self.qp) for p, q in sorted(self.asks.items())[:10])
        text += "".join(_fmt(p, self.pp) + _fmt(q, self.qp) for p, q in sorted(self.bids.items(), reverse=True)[:10])
        return zlib.crc32(text.encode())

    def top(self):
        bid = max(self.bids) if self.bids else None
        ask = min(self.asks) if self.asks else None
        return bid, ask


def normalize(message: dict, receipt_ns: int, session: str) -> list[dict]:
    """Map one decoded Kraken frame to schema-v1 observation records (may be empty)."""
    channel = message.get("channel")
    if channel not in {"trade", "ticker", "book", "ohlc"}:
        return []
    kind = message.get("type")
    rows = []
    for item in message.get("data", []):
        symbol = item["symbol"]
        base = {"schema_version": SCHEMA_VERSION, "classification": "B_live_observation",
                "provider": "kraken", "venue": "KRAKEN", "feed": "kraken-ws-v2-public",
                "data_class": "realtime_exchange_specific", "channel": channel, "message_type": kind,
                "symbol": symbol, "instrument_id": instrument_id(symbol), "session": session,
                "receipt_ts_ns": receipt_ns}
        if channel == "trade":
            rows.append(dict(base, event_ts=_ts(item.get("timestamp")), sequence=int(item["trade_id"]),
                             price=_num(item["price"]), qty=_num(item["qty"]), side=item.get("side"),
                             ord_type=item.get("ord_type"),
                             dedup_key=f"kraken|trade|{symbol}|{item['trade_id']}"))
        elif channel == "ticker":
            fields = {k: _num(item.get(k)) for k in ("bid", "bid_qty", "ask", "ask_qty", "last", "volume",
                                                     "vwap", "low", "high", "change", "change_pct")}
            event = _ts(item.get("timestamp"))
            content = json.dumps(fields, sort_keys=True)
            rows.append(dict(base, event_ts=event, sequence=None, **fields,
                             dedup_key=f"kraken|ticker|{symbol}|{event}|{zlib.crc32(content.encode())}"))
        elif channel == "ohlc":
            fields = {k: _num(item.get(k)) for k in ("open", "high", "low", "close", "volume", "vwap", "trades")}
            begin = _ts(item.get("interval_begin"))
            content = json.dumps(fields, sort_keys=True)
            # Kraken's ohlc timestamp is deprecated and is not an event time: no latency is derived from it.
            rows.append(dict(base, event_ts=None, provider_timestamp=_ts(item.get("timestamp")), interval_begin=begin,
                             interval_minutes=item.get("interval"), sequence=None, **fields,
                             dedup_key=f"kraken|ohlc|{symbol}|{begin}|{zlib.crc32(content.encode())}"))
        else:
            levels = {"bids": [[_num(x["price"]), _num(x["qty"])] for x in item.get("bids", [])],
                      "asks": [[_num(x["price"]), _num(x["qty"])] for x in item.get("asks", [])]}
            event = _ts(item.get("timestamp"))
            rows.append(dict(base, event_ts=event, sequence=None, checksum=item.get("checksum"),
                             levels=json.dumps(levels, separators=(",", ":")),
                             dedup_key=f"kraken|book|{symbol}|{kind}|{event}|{item.get('checksum')}"))
    return rows
