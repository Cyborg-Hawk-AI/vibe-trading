"""Compatibility interface for disabled research-branch order routing."""

from __future__ import annotations

import datetime as dt
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from autotrader.bootstrap import state_dir
from autotrader.config import PipelineConfig


class InterlockError(RuntimeError):
    """An order was refused by a safety interlock."""


@dataclass
class OrderRequest:
    symbol: str            # e.g. "AAPL" (equity) or "BTC/USDT" (crypto)
    side: str              # "buy" | "sell"
    notional_usd: float
    sleeve: str            # "equities" | "equities_penny" | "crypto"


def _audit_path() -> Path:
    return state_dir() / "live_orders.jsonl"


def _audit(event: dict[str, Any]) -> None:
    event = {"ts": time.time(), **event}
    with _audit_path().open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, default=str) + "\n")


class LiveConnector:
    """Order router for ONE validated strategy. Constructing it does not
    place orders or open network connections; every order re-checks every
    interlock."""

    def __init__(self, cfg: PipelineConfig, gid: str, *, gate_passed: bool):
        self.cfg = cfg
        self.gid = gid
        self.gate_passed = gate_passed
        self._day = dt.date.today()
        self._daily_pnl_usd = 0.0

    # ------------------------------------------------------------------
    # Interlocks
    # ------------------------------------------------------------------
    def check_interlocks(self, order: OrderRequest | None = None) -> None:
        """Deny routing until Phase 9, irrespective of caller or paper state."""
        raise InterlockError("Broker order routing is disabled during research. Phase 9 approval is required.")

    def _roll_day(self) -> None:
        today = dt.date.today()
        if today != self._day:
            self._day = today
            self._daily_pnl_usd = 0.0

    def record_fill_pnl(self, pnl_usd: float) -> None:
        """Feed realized PnL back so the daily-loss kill switch has data."""
        self._roll_day()
        self._daily_pnl_usd += pnl_usd

    # ------------------------------------------------------------------
    # Order routing
    # ------------------------------------------------------------------
    def place_order(self, order: OrderRequest) -> dict[str, Any]:
        """Audit and refuse an order attempt."""
        try:
            self.check_interlocks(order)
        except InterlockError as exc:
            _audit({"gid": self.gid, "refused": str(exc), "order": vars(order)})
            raise
        raise InterlockError("Broker order routing is disabled during research")


def live_status(cfg: PipelineConfig, gid: str, *, gate_passed: bool) -> dict[str, Any]:
    """Return the reason routing is disabled."""
    try:
        LiveConnector(cfg, gid, gate_passed=gate_passed).check_interlocks()
    except InterlockError as exc:
        return {"live_eligible": False, "blocked_by": str(exc)}
    return {"live_eligible": False, "blocked_by": "Broker order routing is disabled during research"}
