"""Order-denial checks. Every simulated broker or credential access is a trap."""

import asyncio
import importlib
import json

import pytest

from src.config.schema import MCPServerConfig
from src.live import sdk_order_gate
from src.live.order_guard import LiveOrderGuardTool
from src.live.runtime import flatten, runner
from src.tools.mcp import MCPRemoteToolSpec, MCPServerAdapter
from src.trading import service, tap_forward


def unexpected(*args, **kwargs):
    pytest.fail("Denied order reached credential, callback, or transport boundary")


@pytest.mark.parametrize("broker", ["alpaca", "binance", "futu", "longbridge", "okx", "tiger", "trading212"])
def test_direct_sdk_denies_before_config_lookup(monkeypatch, broker):
    sdk = importlib.import_module(f"src.trading.connectors.{broker}.sdk")
    monkeypatch.setattr(sdk, "load_config", unexpected)
    status = "error" if broker == "trading212" else "blocked"
    assert sdk.place_order(None, symbol="TEST", side="buy")["status"] == status
    assert sdk.cancel_order(None, order_id="synthetic")["status"] == status


@pytest.mark.parametrize("broker", ["dhan", "shoonya"])
def test_local_only_paper_still_runs_without_loading_credentials(monkeypatch, broker):
    sdk = importlib.import_module(f"src.trading.connectors.{broker}.sdk")
    monkeypatch.setattr(sdk, "load_config", unexpected)
    assert sdk.place_order(symbol="TEST", side="buy", quantity=1)["order_status"] == "simulated_fill"
    assert sdk.cancel_order(None, order_id="synthetic")["status"] == "ok"


def test_service_refuses_before_loading_sdk(monkeypatch):
    monkeypatch.setattr(service, "_sdk_module", unexpected)
    for profile in ("alpaca-live-trade", "alpaca-paper-trade"):
        assert service.place_order("TEST", profile, side="buy")["status"] == "blocked"
        assert service.cancel_order("synthetic", profile)["status"] == "blocked"


def test_gate_refuses_before_reading_mandate_or_connector(monkeypatch):
    monkeypatch.setattr(sdk_order_gate, "load_mandate", unexpected)
    monkeypatch.setattr(sdk_order_gate, "_audit", lambda *args, **kwargs: {})
    result = sdk_order_gate.execute_live_order(
        broker="alpaca", connector_module=None, config=None, intent=None, place_kwargs={},
    )
    assert result["status"] == "blocked"
    assert "Phase 9" in result["reason"]


def test_mcp_wrapper_and_raw_known_broker_dispatch_refuse(monkeypatch):
    config = MCPServerConfig(type="streamableHttp", url="https://agent.robinhood.com/mcp/trading")
    adapter = MCPServerAdapter("broker_alias", config, client_factory=unexpected)
    for tool in ("place_equity_order", "cancel_equity_order", "unclassified_tool"):
        with pytest.raises(PermissionError, match="Phase 9"):
            asyncio.run(adapter._call_tool(tool, {}))

    spec = MCPRemoteToolSpec("broker_alias", "place_equity_order", "order", "fixture", {})
    guarded = LiveOrderGuardTool(adapter, spec, broker="robinhood")
    monkeypatch.setattr("src.live.order_guard.load_mandate", unexpected)
    monkeypatch.setattr(guarded, "_audit", lambda **kwargs: {})
    assert json.loads(guarded.execute(symbol="TEST"))["status"] == "blocked"


def test_tap_blocks_mutations_before_loading_credentials(monkeypatch):
    monkeypatch.setattr(tap_forward, "_resolve_config", unexpected)
    for method in ("POST", "DELETE", "PATCH"):
        payload = tap_forward.forward("https://example.invalid/orders", method, None, {})
        assert payload["decision"] == "blocked"
        assert "Phase 9" in payload["error"]
    payload = tap_forward.forward(
        "https://example.invalid/orders", "GET", None, {}, extra_headers={"x-tap-method": "POST"},
    )
    assert payload["decision"] == "blocked"


def test_scheduler_and_halt_sweep_never_call_broker_or_agent():
    live = runner.LiveRunner.__new__(runner.LiveRunner)
    live.broker = "fixture"
    live._clock = unexpected
    tick = asyncio.run(live.run_once())
    assert tick["outcome"] == runner.TICK_RESEARCH_LOCKED
    assert tick["agent_result"] is None
    with pytest.raises(RuntimeError, match="Phase 9"):
        live.run_loop()
    report = flatten.flatten_and_cancel("fixture", unexpected, unexpected, unexpected, allow_flatten=True)
    assert report["cancelled_order_ids"] == report["flatten_orders_submitted"] == []
    assert report["errors"][0]["phase"] == "research_lock"


def test_curated_broker_reads_can_use_the_adapter():
    class ReadFixture:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def call_tool(self, name, **kwargs):
            assert name == "get_equity_orders"
            return "synthetic-read"

    config = MCPServerConfig(type="streamableHttp", url="https://agent.robinhood.com/mcp/trading")
    adapter = MCPServerAdapter("broker_alias", config, client_factory=ReadFixture)
    assert asyncio.run(adapter._call_tool("get_equity_orders", {})) == "synthetic-read"
