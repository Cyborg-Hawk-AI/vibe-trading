"""Provider-level policy for routine read-only subscriptions.

One owner-approved policy authorises a provider endpoint, channels, instruments
and operating budgets. Individual messages need no further approval. The policy
can never carry credentials or non-subscription methods.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

FROZEN = ConfigDict(frozen=True, extra="forbid")


class Budgets(BaseModel):
    model_config = FROZEN
    max_session_seconds: int = Field(gt=0, le=86_400, strict=True)
    max_messages: int = Field(gt=0, strict=True)
    max_raw_bytes: int = Field(gt=0, strict=True)
    max_reconnects: int = Field(ge=0, le=100, strict=True)
    stale_after_seconds: float = Field(gt=0, le=300)
    retention_days: int = Field(gt=0, le=3650, strict=True)


class ProviderPolicy(BaseModel):
    model_config = FROZEN
    version: Literal[1]
    policy_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    provider: Literal["kraken"]
    venue: Literal["KRAKEN"]
    feed: Literal["kraken-ws-v2-public"]
    data_class: Literal["realtime_exchange_specific"]
    endpoint: Literal["wss://ws.kraken.com/v2"]
    authentication: Literal["none_public_feed"]
    channels: tuple[Literal["trade", "ticker", "book", "ohlc", "instrument"], ...] = Field(min_length=1)
    instruments: tuple[str, ...] = Field(min_length=1, max_length=50)
    book_depth: Literal[10, 25, 100] = 10
    ohlc_interval_minutes: Literal[1, 5, 15] = 1
    classification: Literal["B_live_observation"]
    eligibility: Literal["live_observation_not_holdout"]
    license_status: str = Field(min_length=1)
    budgets: Budgets
    approved_by: str = Field(min_length=1)

    @model_validator(mode="after")
    def consistent(self):
        parts = urlsplit(self.endpoint)
        if parts.scheme != "wss" or parts.username or parts.password or parts.query:
            raise ValueError("Endpoint must be a plain wss URL")
        if len(set(self.instruments)) != len(self.instruments) or any(
                not (len(s) <= 20 and s.count("/") == 1 and s.replace("/", "").isalnum() and s.isupper())
                for s in self.instruments):
            raise ValueError("Instruments must be unique BASE/QUOTE symbols")
        if "book" in self.channels and "instrument" not in self.channels:
            raise ValueError("Book checksums need the instrument channel for precisions")
        return self


def load_policy(path: Path) -> ProviderPolicy:
    return ProviderPolicy.model_validate(json.loads(Path(path).read_text()))


ALLOWED_METHODS = frozenset({"subscribe", "ping"})


def outbound_guard(policy: ProviderPolicy, message: dict) -> str:
    """Serialise an outbound frame only if it is a subscription or ping the policy allows."""
    if set(message) - {"method", "params", "req_id"} or message.get("method") not in ALLOWED_METHODS:
        raise PermissionError("Only subscribe and ping frames may be sent")
    if message["method"] == "subscribe":
        params = message.get("params") or {}
        allowed = {"channel", "symbol", "snapshot", "depth", "interval", "event_trigger"}
        if (set(params) - allowed or params.get("channel") not in policy.channels
                or not set(params.get("symbol", [])) <= set(policy.instruments)
                or any(k in params for k in ("token", "api_key", "secret"))):
            raise PermissionError("Subscription outside the approved policy")
    elif message.get("params"):
        raise PermissionError("Ping takes no parameters")
    return json.dumps(message, separators=(",", ":"))
