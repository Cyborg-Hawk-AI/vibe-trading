"""Bounded live recording session for an approved provider policy.

python -m marketdata_live.recorder --policy POLICY.json --out DIR --seconds N [--force-reconnect-after S]

Writes, under DIR/<provider>/<session>/ (outside Git):
  raw.jsonl              every received frame with its local receipt time (audit)
  <channel>.jsonl        normalized schema-v1 observations, deduplicated
  <channel>.parquet      the same, zstd Parquet
  events.jsonl           connection, gap, stale, checksum and outage events
  manifest.json          counts, coverage, latency, freshness, quality and SHA-256 of every file
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import statistics
import time
import uuid
from collections import OrderedDict, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from marketdata_live import SCHEMA_VERSION, kraken
from marketdata_live.policy import ProviderPolicy, load_policy, outbound_guard


class Session:
    def __init__(self, policy: ProviderPolicy, out_root: Path, connect=None, sleep=asyncio.sleep, compact=False):
        self.compact = compact
        if connect is None:
            from websockets.asyncio.client import connect
        self.policy, self.connect, self.sleep = policy, connect, sleep
        self.id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
        self.dir = Path(out_root) / policy.provider / self.id
        self.dir.mkdir(parents=True, exist_ok=False)
        self.files = {}
        self.seen: OrderedDict[str, None] = OrderedDict()
        self.last_seq, self.last_event = {}, {}
        self.books, self.precision = {}, {}
        self.latency_ms = defaultdict(list)
        self.coverage = {}
        self.counts = defaultdict(int)
        self.raw_bytes = 0
        self.resync = False
        self.pings, self.clock_probes, self.next_req = {}, [], 1000

    # ------------------------------------------------------------ storage
    def write(self, name: str, record: dict):
        handle = self.files.get(name)
        if handle is None:
            handle = self.files[name] = open(self.dir / f"{name}.jsonl", "a", encoding="utf-8")
        handle.write(json.dumps(record, separators=(",", ":"), default=str) + "\n")

    def event(self, kind: str, **detail):
        self.counts[f"event_{kind}"] += 1
        self.write("events", {"ts": datetime.now(UTC).isoformat(), "event": kind, **detail})

    # ------------------------------------------------------------ message handling
    def handle(self, frame: str, receipt_ns: int):
        self.raw_bytes += len(frame.encode())
        self.counts["frames"] += 1
        self.write("raw", {"receipt_ts_ns": receipt_ns, "frame": frame})
        message = kraken.parse(frame)
        channel = message.get("channel")
        if message.get("method") == "pong":
            sent = self.pings.pop(message.get("req_id"), None)
            if sent is not None and message.get("time_in"):
                server = datetime.fromisoformat(str(message["time_in"]).replace("Z", "+00:00")).timestamp() * 1e3
                rtt = (receipt_ns - sent) / 1e6
                self.clock_probes.append({"rtt_ms": rtt, "offset_ms": server - (sent + receipt_ns) / 2e6})
                self.event("clock_probe", **self.clock_probes[-1])
            return
        if "method" in message:
            self.event("ack", method=message["method"], success=message.get("success"),
                       error=message.get("error"), result=message.get("result"))
            return
        if channel == "heartbeat":
            self.counts["heartbeats"] += 1
            return
        if channel == "status":
            self.event("status", data=message.get("data"))
            return
        if channel == "instrument":
            for pair in message.get("data", {}).get("pairs", []):
                if pair["symbol"] in self.policy.instruments:
                    self.precision[pair["symbol"]] = (int(pair["price_precision"]), int(pair["qty_precision"]))
            return
        if channel == "book":
            self.track_book(message)
        for row in kraken.normalize(message, receipt_ns, self.id):
            self.record(row)

    def track_book(self, message):
        snapshot = message.get("type") == "snapshot"
        for item in message.get("data", []):
            symbol = item["symbol"]
            if symbol not in self.precision:
                self.event("book_unverifiable", symbol=symbol, reason="instrument precision not yet received")
                continue
            book = self.books.get(symbol)
            if book is None or snapshot:
                book = self.books[symbol] = kraken.Book(self.policy.book_depth, *self.precision[symbol])
            book.update(item, snapshot)
            if book.checksum() == int(item["checksum"]):
                self.counts["book_checksum_ok"] += 1
            else:
                self.counts["book_checksum_fail"] += 1
                self.event("book_checksum_mismatch", symbol=symbol, expected=item["checksum"])
                self.resync = True

    def record(self, row: dict):
        key = row["dedup_key"]
        if key in self.seen:
            self.counts["duplicates_dropped"] += 1
            return
        self.seen[key] = None
        if len(self.seen) > 500_000:
            self.seen.popitem(last=False)
        flags = []
        stream = (row["channel"], row["symbol"])
        if row["channel"] == "trade":
            last = self.last_seq.get(row["symbol"])
            if last is not None and row["sequence"] > last + 1:
                self.counts["trade_gaps"] += 1
                self.counts["trade_ids_missing"] += row["sequence"] - last - 1
                self.event("trade_gap", symbol=row["symbol"], after=last, next=row["sequence"])
                flags.append("after_gap")
            if last is None or row["sequence"] > last:
                self.last_seq[row["symbol"]] = row["sequence"]
            else:
                flags.append("late_sequence")
        if row["event_ts"]:
            event = datetime.fromisoformat(row["event_ts"])
            if stream in self.last_event and event < self.last_event[stream]:
                self.counts["out_of_order"] += 1
                flags.append("out_of_order")
            else:
                self.last_event[stream] = event
            if row["message_type"] == "update":
                self.latency_ms[row["channel"]].append(row["receipt_ts_ns"] / 1e6 - event.timestamp() * 1e3)
            first, last_seen = self.coverage.get(stream, (row["event_ts"], row["event_ts"]))
            self.coverage[stream] = (min(first, row["event_ts"]), max(last_seen, row["event_ts"]))
        row["quality_flags"] = flags
        self.counts[f"observations_{row['channel']}"] += 1
        self.write(row["channel"], row)

    # ------------------------------------------------------------ connection loop
    async def run(self, seconds: float, force_reconnect_after: float | None = None) -> dict:
        budgets = self.policy.budgets
        seconds = min(seconds, budgets.max_session_seconds)
        start = time.monotonic()
        self.started = datetime.now(UTC)
        reconnects, forced, done, last_message = 0, False, False, time.monotonic()
        while not done:
            try:
                async with self.connect(self.policy.endpoint, open_timeout=10, ping_interval=None,
                                        max_size=4 * 1024 * 1024) as ws:
                    self.event("connected", attempt=reconnects)
                    self.resync = False
                    for message in kraken.subscriptions(self.policy):
                        await ws.send(outbound_guard(self.policy, message))
                        await self.sleep(0.2)
                    next_ping = 0.0
                    while True:
                        if time.monotonic() >= next_ping:
                            self.next_req += 1
                            self.pings[self.next_req] = time.time_ns()
                            await ws.send(outbound_guard(self.policy, {"method": "ping", "req_id": self.next_req}))
                            next_ping = time.monotonic() + 15
                        remaining = seconds - (time.monotonic() - start)
                        if remaining <= 0:
                            done = True
                            break
                        try:
                            frame = await asyncio.wait_for(ws.recv(), timeout=min(remaining, budgets.stale_after_seconds))
                        except TimeoutError:
                            if seconds - (time.monotonic() - start) <= 0:
                                done = True
                                break
                            self.event("stale_feed", silent_seconds=round(time.monotonic() - last_message, 3))
                            break
                        last_message = time.monotonic()
                        self.handle(frame if isinstance(frame, str) else frame.decode(), time.time_ns())
                        if self.counts["frames"] >= budgets.max_messages or self.raw_bytes >= budgets.max_raw_bytes:
                            self.event("budget_reached", frames=self.counts["frames"], raw_bytes=self.raw_bytes)
                            done = True
                            break
                        if self.resync:
                            self.event("resync", reason="book checksum mismatch")
                            break
                        if force_reconnect_after and not forced and time.monotonic() - start >= force_reconnect_after:
                            forced = True
                            self.event("forced_disconnect", reason="reconnection test")
                            break
            except Exception as exc:  # provider outage, network error or protocol error
                self.event("outage", error=f"{type(exc).__name__}: {exc}"[:300])
            if done:
                break
            reconnects += 1
            if reconnects > budgets.max_reconnects or time.monotonic() - start >= seconds:
                self.event("stopped", reason="reconnect budget or session time exhausted")
                break
            await self.sleep(min(2 ** (reconnects - 1), 30))
        self.counts["reconnects"] = reconnects
        return self.finalize()

    # ------------------------------------------------------------ manifest
    def finalize(self) -> dict:
        for handle in self.files.values():
            handle.close()
        self.files = {}
        ended = datetime.now(UTC)
        parquet = {}
        try:
            import pyarrow.json as pj
            import pyarrow.parquet as pq

            for channel in ("trade", "ticker", "book", "ohlc"):
                source = self.dir / f"{channel}.jsonl"
                if source.exists():
                    table = pj.read_json(source)
                    pq.write_table(table, self.dir / f"{channel}.parquet", compression="zstd")
                    parquet[channel] = table.num_rows
        except Exception as exc:
            self.event("parquet_failed", error=str(exc)[:300])
        if self.compact:
            # Keep verified Parquet plus gzipped raw frames; drop normalized JSONL only when row counts match.
            import gzip
            import shutil

            for channel, rows in parquet.items():
                source = self.dir / f"{channel}.jsonl"
                with open(source, "rb") as handle:
                    if sum(1 for _ in handle) == rows:
                        source.unlink()
            raw = self.dir / "raw.jsonl"
            with open(raw, "rb") as src, gzip.open(self.dir / "raw.jsonl.gz", "wb", compresslevel=6) as dst:
                shutil.copyfileobj(src, dst)
            raw.unlink()

        def pct(values, q):
            return round(statistics.quantiles(values, n=100)[q - 1], 3) if len(values) >= 2 else None

        latency = {c: {"n": len(v), "p50_ms": pct(v, 50), "p95_ms": pct(v, 95), "max_ms": round(max(v), 3),
                       "min_ms": round(min(v), 3)} for c, v in self.latency_ms.items() if v}
        for handle in self.files.values():
            handle.close()
        offsets = sorted(p["offset_ms"] for p in self.clock_probes)
        offset = statistics.median(offsets) if offsets else None
        clock = {"probes": len(offsets), "median_server_minus_local_ms": None if offset is None else round(offset, 3),
                 "median_rtt_ms": round(statistics.median(p["rtt_ms"] for p in self.clock_probes), 3) if offsets else None,
                 "method": "Kraken ping/pong time_in against local send/receive midpoint"}
        corrected = {c: {"p50_ms": round(statistics.median(v) + offset, 3), "min_ms": round(min(v) + offset, 3)}
                     for c, v in self.latency_ms.items() if v and offset is not None}
        manifest = {
            "clock_offset": clock, "latency_clock_corrected": corrected,
            "schema_version": SCHEMA_VERSION, "session": self.id, "policy_id": self.policy.policy_id,
            "policy_sha256": hashlib.sha256(json.dumps(self.policy.model_dump(mode="json"), sort_keys=True).encode()).hexdigest(),
            "provider": self.policy.provider, "venue": self.policy.venue, "feed": self.policy.feed,
            "data_class": self.policy.data_class, "classification": self.policy.classification,
            "eligibility": self.policy.eligibility, "license_status": self.policy.license_status,
            "started": self.started.isoformat(), "ended": ended.isoformat(),
            "counts": dict(sorted(self.counts.items())), "raw_bytes": self.raw_bytes, "parquet_rows": parquet,
            "latency_receipt_minus_event": latency,
            "coverage": {f"{c}|{s}": {"first_event": a, "last_event": b} for (c, s), (a, b) in sorted(self.coverage.items())},
            "freshness_seconds_at_end": {f"{c}|{s}": round(ended.timestamp() - datetime.fromisoformat(b).timestamp(), 3)
                                         for (c, s), (_, b) in sorted(self.coverage.items())},
            "order_capability": "none: subscribe/ping frames only, public feed, no credentials",
        }
        manifest["files"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                             for p in sorted(self.dir.iterdir()) if p.is_file()}
        (self.dir / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True, default=str) + "\n")
        for path in self.dir.iterdir():
            os.chmod(path, 0o444)
        return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seconds", type=float, required=True)
    parser.add_argument("--force-reconnect-after", type=float)
    parser.add_argument("--compact", action="store_true", help="keep Parquet and gzipped raw frames only")
    args = parser.parse_args(argv)
    policy = load_policy(args.policy)
    manifest = asyncio.run(Session(policy, args.out, compact=args.compact).run(args.seconds, args.force_reconnect_after))
    print(json.dumps({k: manifest[k] for k in ("session", "counts", "latency_receipt_minus_event", "raw_bytes")},
                     indent=1, default=str))


if __name__ == "__main__":
    main()
