import ast
import asyncio
import json
from pathlib import Path

import pytest

from marketdata_live import kraken
from marketdata_live.policy import ProviderPolicy, outbound_guard
from marketdata_live.recorder import Session

POLICY = dict(version=1, policy_id="kraken-public-test", provider="kraken", venue="KRAKEN", feed="kraken-ws-v2-public",
              data_class="realtime_exchange_specific", endpoint="wss://ws.kraken.com/v2", authentication="none_public_feed",
              channels=["instrument", "trade", "ticker", "book"], instruments=["BTC/USD"], book_depth=10,
              classification="B_live_observation", eligibility="live_observation_not_holdout",
              license_status="test", approved_by="test",
              budgets=dict(max_session_seconds=60, max_messages=10_000, max_raw_bytes=1 << 24, max_reconnects=3,
                           stale_after_seconds=5, retention_days=30))


def trade(tid, ts, kind="update"):
    return json.dumps({"channel": "trade", "type": kind, "data": [
        {"symbol": "BTC/USD", "side": "buy", "price": 42000.1, "qty": 0.5, "ord_type": "market",
         "trade_id": tid, "timestamp": ts}]})


def book(kind, bids, asks, ts=None, checksum=None):
    data = {"symbol": "BTC/USD", "bids": [{"price": p, "qty": q} for p, q in bids],
            "asks": [{"price": p, "qty": q} for p, q in asks]}
    model = kraken.Book(10, 1, 8)
    model.update(json.loads(json.dumps(data), parse_float=kraken.Decimal), True)
    data["checksum"] = model.checksum() if checksum is None else checksum
    if ts:
        data["timestamp"] = ts
    return json.dumps({"channel": "book", "type": kind, "data": [data]})


INSTRUMENT = json.dumps({"channel": "instrument", "type": "snapshot", "data": {
    "assets": [], "pairs": [{"symbol": "BTC/USD", "price_precision": 1, "qty_precision": 8}]}})


class FakeSocket:
    def __init__(self, frames):
        self.frames, self.sent = list(frames), []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def recv(self):
        if not self.frames:
            raise ConnectionError("server closed")
        return self.frames.pop(0)


def fake_connect(*connections):
    queue = list(connections)
    sockets = []

    def connect(url, **kw):
        assert url == "wss://ws.kraken.com/v2" and kw["ping_interval"] is None
        sockets.append(FakeSocket(queue.pop(0) if queue else []))
        return sockets[-1]
    return connect, sockets


async def no_sleep(_):
    return None


def run(tmp_path, *connections, seconds=0.5):
    connect, sockets = fake_connect(*connections)
    session = Session(ProviderPolicy.model_validate(POLICY), tmp_path, connect=connect, sleep=no_sleep)
    return asyncio.run(session.run(seconds)), session, sockets


def test_reconnect_deduplicates_snapshot_replay_and_detects_trade_gap(tmp_path):
    first = [INSTRUMENT, trade(100, "2026-12-10T00:00:00Z", "snapshot"), trade(101, "2026-12-10T00:00:01Z")]
    second = [INSTRUMENT, trade(100, "2026-12-10T00:00:00Z", "snapshot"), trade(101, "2026-12-10T00:00:01Z", "snapshot"),
              trade(105, "2026-12-10T00:00:05Z"), trade(104, "2026-12-10T00:00:04.5Z")]
    manifest, session, sockets = run(tmp_path, first, second)
    counts = manifest["counts"]
    assert counts["observations_trade"] == 4 and counts["duplicates_dropped"] == 2
    assert counts["trade_gaps"] == 1 and counts["trade_ids_missing"] == 3 and counts["out_of_order"] == 1
    assert counts["event_outage"] >= 2 and counts["reconnects"] >= 1
    rows = [json.loads(line) for line in (session.dir / "trade.jsonl").read_text().splitlines()]
    assert [r["sequence"] for r in rows] == [100, 101, 105, 104]
    assert rows[2]["quality_flags"] == ["after_gap"] and "out_of_order" in rows[3]["quality_flags"]
    assert all(r["instrument_id"] == "CRYPTO_SPOT:BTC/USD@KRAKEN" and r["venue"] == "KRAKEN" for r in rows)
    assert {m["method"] for s in sockets for m in s.sent} == {"subscribe", "ping"}
    assert set(manifest["files"]) >= {"raw.jsonl", "trade.jsonl", "trade.parquet", "events.jsonl"}


def test_book_checksum_verified_and_mismatch_forces_resync(tmp_path):
    good = [INSTRUMENT, book("snapshot", [(42000.0, 1.0), (41999.5, 2.0)], [(42000.5, 0.25), (42001.0, 3.0)]),
            book("update", [(42000.0, 1.0), (41999.5, 2.0)], [(42000.5, 0.25), (42001.0, 3.0)],
                 ts="2026-12-10T00:00:00Z", checksum=123)]
    manifest, _, _ = run(tmp_path, good)
    assert manifest["counts"]["book_checksum_ok"] == 1 and manifest["counts"]["book_checksum_fail"] == 1
    assert manifest["counts"]["event_resync"] == 1


def test_book_levels_follow_kraken_update_rules():
    model = kraken.Book(10, 1, 8)
    model.update({"bids": [{"price": "10.0", "qty": "1"}], "asks": [{"price": "11.0", "qty": "2"}]}, True)
    model.update({"bids": [{"price": "10.0", "qty": "0"}, {"price": "9.5", "qty": "3"}], "asks": []}, False)
    assert model.top() == (kraken.Decimal("9.5"), kraken.Decimal("11.0"))
    assert kraken._fmt(kraken.Decimal("0.0005"), 8) == "50000"


@pytest.mark.parametrize("message", [
    {"method": "add_order", "params": {"order_type": "market"}},
    {"method": "subscribe", "params": {"channel": "executions", "symbol": ["BTC/USD"]}},
    {"method": "subscribe", "params": {"channel": "trade", "symbol": ["ETH/USD"]}},
    {"method": "subscribe", "params": {"channel": "trade", "symbol": ["BTC/USD"], "token": "x"}},
    {"method": "ping", "params": {"x": 1}},
])
def test_outbound_guard_refuses_anything_but_policy_subscriptions(message):
    with pytest.raises(PermissionError):
        outbound_guard(ProviderPolicy.model_validate(POLICY), message)


@pytest.mark.parametrize("change", [{"endpoint": "wss://ws-auth.kraken.com/v2"}, {"authentication": "api_key"},
                                    {"instruments": ["btc/usd"]}, {"channels": ["book"]}])
def test_policy_rejects_auth_endpoints_and_inconsistent_scope(change):
    with pytest.raises(ValueError):
        ProviderPolicy.model_validate(dict(POLICY, **change))


def test_stale_feed_triggers_reconnect_within_budget(tmp_path):
    class Silent(FakeSocket):
        async def recv(self):
            await asyncio.sleep(10)

    policy = ProviderPolicy.model_validate(dict(POLICY, budgets=dict(POLICY["budgets"], stale_after_seconds=0.05,
                                                                      max_reconnects=1)))
    session = Session(policy, tmp_path, connect=lambda url, **kw: Silent([]), sleep=no_sleep)
    manifest = asyncio.run(session.run(5))
    assert manifest["counts"]["event_stale_feed"] == 2 and manifest["counts"]["reconnects"] == 2


def test_package_cannot_reach_trading_or_broker_code():
    forbidden = ("livetrader", "autotrader", "agent", "backtest", "alpaca", "ccxt", "TradingAgents")
    for path in Path(kraken.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            assert not any(n.split(".")[0] in forbidden for n in names), (path, names)


def test_compact_session_keeps_verified_parquet_and_reader_checks_hashes(tmp_path):
    from marketdata_live.reader import load_live

    frames = [INSTRUMENT, trade(100, "2026-12-10T00:00:00Z", "snapshot"), trade(101, "2026-12-10T00:00:01Z")]
    connect, _ = fake_connect(frames)
    session = Session(ProviderPolicy.model_validate(dict(POLICY, budgets=dict(POLICY["budgets"], max_reconnects=0))),
                      tmp_path, connect=connect, sleep=no_sleep, compact=True)
    manifest = asyncio.run(session.run(0.5))
    names = set(manifest["files"])
    assert "raw.jsonl.gz" in names and "trade.parquet" in names and "trade.jsonl" not in names
    frame, meta = load_live(session.dir, "trade")
    assert list(frame["sequence"]) == [100, 101] and meta["venue"] == "KRAKEN"
    target = session.dir / "trade.parquet"
    target.chmod(0o644)
    target.write_bytes(target.read_bytes()[:-1] + b"x")
    with pytest.raises(ValueError):
        load_live(session.dir, "trade")
