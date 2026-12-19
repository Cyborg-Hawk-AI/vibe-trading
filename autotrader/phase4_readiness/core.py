"""Order ledger, state machine, risk controls, reconciliation and decay monitoring (mock execution only)."""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path

STATES = {"NEW": {"SUBMITTED", "REJECTED"},
          "SUBMITTED": {"ACKED", "REJECTED", "UNKNOWN"},
          "ACKED": {"PARTIAL", "FILLED", "CANCELED", "UNKNOWN"},
          "PARTIAL": {"PARTIAL", "FILLED", "CANCELED", "UNKNOWN"},
          "UNKNOWN": {"ACKED", "PARTIAL", "FILLED", "CANCELED", "REJECTED"},
          "FILLED": set(), "CANCELED": set(), "REJECTED": set()}
TERMINAL = {"FILLED", "CANCELED", "REJECTED"}


class Refused(RuntimeError):
    pass


def _h(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class OrderLedger:
    """Append-only, hash-chained JSONL. Idempotent on client_order_id; state rebuilt from the file on restart."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.orders: dict[str, dict] = {}
        self.fills: dict[str, float] = {}
        self.seen_fill_ids: set[str] = set()
        self.head = "0" * 64
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                e = json.loads(line)
                body = {k: v for k, v in e.items() if k != "sha256"}
                if body["prev"] != self.head or _h(body) != e["sha256"]:
                    raise Refused("ledger chain broken: refuse to trade until reconciled")
                self.head = e["sha256"]
                self._apply(e)

    def _apply(self, e):
        k, o = e["kind"], e["order"]
        if k == "create":
            self.orders[o["client_order_id"]] = {**o, "state": "NEW", "filled_qty": 0.0}
        elif k == "transition":
            self.orders[o["client_order_id"]]["state"] = e["to"]
        elif k == "fill":
            self.seen_fill_ids.add(e["fill_id"])
            rec = self.orders[o["client_order_id"]]
            rec["filled_qty"] += e["qty"]
            sym = rec["symbol"]
            self.fills[sym] = self.fills.get(sym, 0.0) + (e["qty"] if rec["side"] == "buy" else -e["qty"])

    def _append(self, e):
        body = {**e, "prev": self.head, "ts": e.get("ts", time.time())}
        body["sha256"] = _h(body)
        with self.path.open("a") as f:
            f.write(json.dumps(body, sort_keys=True) + "\n")
        self.head = body["sha256"]
        self._apply(body)

    def create(self, order: dict) -> bool:
        """False if the client_order_id already exists (duplicate-order prevention)."""
        if order["client_order_id"] in self.orders:
            return False
        self._append({"kind": "create", "order": order})
        return True

    def transition(self, cid: str, to: str):
        cur = self.orders[cid]["state"]
        if to not in STATES[cur]:
            raise Refused(f"illegal transition {cur} -> {to}")
        self._append({"kind": "transition", "order": {"client_order_id": cid}, "to": to})

    def fill(self, cid: str, fill_id: str, qty: float):
        if fill_id in self.seen_fill_ids:
            return False                                   # duplicate fill message: idempotent
        o = self.orders[cid]
        if o["filled_qty"] + qty > o["qty"] + 1e-12:
            raise Refused("overfill")
        self._append({"kind": "fill", "order": {"client_order_id": cid}, "fill_id": fill_id, "qty": qty})
        to = "FILLED" if abs(self.orders[cid]["filled_qty"] - o["qty"]) < 1e-12 else "PARTIAL"
        if self.orders[cid]["state"] != to or to == "PARTIAL":
            self.transition(cid, to)
        return True

    def open_orders(self):
        return [o for o in self.orders.values() if o["state"] not in TERMINAL]


@dataclass
class Limits:
    max_gross_usd: float
    max_symbol_usd: float
    daily_loss_usd: float
    max_data_age_s: float
    max_orders_per_day: int


@dataclass
class ActivationGate:
    """All must be evidence digests. Missing any -> every order is refused."""
    phase3_qualification_sha256: str | None = None
    founder_approval_sha256: str | None = None
    employer_compliance_sha256: str | None = None
    mode: str = "mock"                                  # the only mode this package supports

    def check(self):
        missing = [k for k, v in self.__dict__.items() if k.endswith("sha256") and not v]
        if missing or self.mode != "mock":
            raise Refused("Phase 4 not activated: " + ", ".join(missing or ["non-mock mode"]))


@dataclass
class RiskEngine:
    limits: Limits
    kill_switch: Path
    realised_pnl_today: float = 0.0
    orders_today: int = 0
    positions_usd: dict = field(default_factory=dict)

    def check(self, symbol: str, side: str, notional: float, data_ts: float, now: float):
        if self.kill_switch.exists():
            raise Refused("kill switch engaged")
        if now - data_ts > self.limits.max_data_age_s:
            raise Refused("stale market data")
        if self.realised_pnl_today <= -self.limits.daily_loss_usd:
            raise Refused("daily loss limit reached")
        if self.orders_today >= self.limits.max_orders_per_day:
            raise Refused("order count limit")
        signed = notional if side == "buy" else -notional
        sym = self.positions_usd.get(symbol, 0.0) + signed
        gross = sum(abs(v) for k, v in self.positions_usd.items() if k != symbol) + abs(sym)
        if abs(sym) > self.limits.max_symbol_usd or gross > self.limits.max_gross_usd:
            raise Refused("exposure limit")
        if side == "sell" and sym < -1e-9:
            raise Refused("short selling not permitted")


class MockBroker:
    """In-memory venue for tests: can disconnect, duplicate fills and lose acknowledgements."""

    def __init__(self):
        self.connected, self.orders, self.positions = True, {}, {}
        self.drop_ack = False

    def submit(self, cid, symbol, side, qty):
        if not self.connected:
            raise ConnectionError("disconnected")
        if cid in self.orders:
            return self.orders[cid]["status"]               # venue-side idempotency
        self.orders[cid] = {"symbol": symbol, "side": side, "qty": qty, "status": "accepted"}
        if self.drop_ack:
            raise TimeoutError("ack lost")
        return "accepted"

    def fill(self, cid, qty):
        o = self.orders[cid]
        self.positions[o["symbol"]] = self.positions.get(o["symbol"], 0.0) + (qty if o["side"] == "buy" else -qty)

    def status(self, cid):
        return self.orders.get(cid, {}).get("status")


class Executor:
    def __init__(self, gate: ActivationGate, risk: RiskEngine, ledger: OrderLedger, broker: MockBroker):
        self.gate, self.risk, self.ledger, self.broker = gate, risk, ledger, broker

    def place(self, cid, symbol, side, qty, price, data_ts, now):
        self.gate.check()
        if cid in self.ledger.orders:
            return self.ledger.orders[cid]["state"]          # retry of the same intent: no second order
        self.risk.check(symbol, side, qty * price, data_ts, now)
        self.ledger.create({"client_order_id": cid, "symbol": symbol, "side": side, "qty": qty, "limit_price": price})
        self.ledger.transition(cid, "SUBMITTED")
        try:
            self.broker.submit(cid, symbol, side, qty)
            self.ledger.transition(cid, "ACKED")
        except (ConnectionError, TimeoutError):
            self.ledger.transition(cid, "UNKNOWN")           # never resubmit blindly; recover via venue status
        self.risk.orders_today += 1
        return self.ledger.orders[cid]["state"]

    def recover(self):
        """After restart/disconnect: resolve UNKNOWN orders from venue status; never duplicate."""
        for o in self.ledger.open_orders():
            if o["state"] == "UNKNOWN":
                st = self.broker.status(o["client_order_id"])
                self.ledger.transition(o["client_order_id"], "ACKED" if st == "accepted" else "REJECTED")


def reconcile(ledger: OrderLedger, broker: MockBroker, tol: float = 1e-9) -> dict:
    syms = set(ledger.fills) | set(broker.positions)
    breaks = {s: (ledger.fills.get(s, 0.0), broker.positions.get(s, 0.0)) for s in syms
              if abs(ledger.fills.get(s, 0.0) - broker.positions.get(s, 0.0)) > tol}
    return {"ok": not breaks, "breaks": breaks}


def decay_monitor(returns, expected_daily_mean: float, sd: float, k: float = .5, h: float = 7.0) -> dict:
    """One-sided CUSUM for a downward shift of the live mean below the registered expectation (in sd units).
    k=.5, h=7: in-control average run length ~7,000 periods (Siegmund approximation); h=5 would be only ~940."""
    s, alarm = 0.0, None
    for i, r in enumerate(returns):
        z = (expected_daily_mean - r) / sd
        s = max(0.0, s + z - k)
        if s > h and alarm is None:
            alarm = i
    return {"alarm_index": alarm, "statistic": s, "finite": math.isfinite(s)}
