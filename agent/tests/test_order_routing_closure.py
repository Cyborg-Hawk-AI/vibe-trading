"""Behavioral refusal of broker mutations across flagged modules (Workstream D).

Every credential, transport and network boundary is a trap. Native tests never
use the legacy_broker_simulation fixture.
"""

import asyncio
import importlib
import inspect
import json

import pytest
import requests

from src.config.schema import MCPServerConfig
from src.live import research_lock
from src.live.registry import _BROKER_CURATED_MAPS, is_broker_mutation_name
from src.live.classification import ToolClass
from src.tools import trading_connector_tool as tools
from src.tools.mcp import MCPServerAdapter, live_broker_key_for_entry
from src.trading import service
from src.trading.connectors.dhan.sdk import DhanConfig
from src.trading.connectors.robinhood import mcp as robinhood_mcp
from src.trading.connectors.shoonya.sdk import ShoonyaConfig
from src.trading.connectors.trading212 import sdk as trading212
from src.trading.profiles import list_profiles

WRITES = sorted({tool for classes in _BROKER_CURATED_MAPS.values()
                 for tool, kind in classes.items() if kind != ToolClass.READ})


def unexpected(*args, **kwargs):
    pytest.fail("Denied mutation reached credential, client or transport boundary")


@pytest.fixture(autouse=True)
def transport_traps(monkeypatch):
    monkeypatch.setattr(requests.Session, "request", unexpected)
    monkeypatch.setattr(trading212, "_request", unexpected)
    monkeypatch.setattr(trading212, "load_config", unexpected)


class ReadFixture:
    calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def call_tool(self, name, **kwargs):
        ReadFixture.calls.append(name)
        return "synthetic-read"


@pytest.mark.parametrize("config", [
    MCPServerConfig(type="stdio", command="synthetic-broker-server"),
    MCPServerConfig(type="streamableHttp", url="https://example.invalid/mcp"),
])
def test_unidentified_broker_server_cannot_dispatch_mutations(config):
    adapter = MCPServerAdapter("my_tools", config, client_factory=unexpected)
    assert live_broker_key_for_entry("my_tools", config) is None  # the alias evades identification
    names = WRITES + ["placeOrder", "submit-order", "close_all_positions", "flatten_positions", "market_buy"]
    for tool in names:
        with pytest.raises(PermissionError, match="Phase 9"):
            asyncio.run(adapter._call_tool(tool, {}))


class DiscoveryFixture(ReadFixture):
    """Synthetic unidentified server: two declared read-only tools, the rest unannotated."""

    async def list_tools(self):
        from mcp import types

        read_only = types.ToolAnnotations(readOnlyHint=True)
        return [types.Tool(name=name, inputSchema={"type": "object"}, annotations=read_only)
                for name in ("get_quote", "search_docs", "place_order")] + [
            types.Tool(name=name, inputSchema={"type": "object"},
                       annotations=types.ToolAnnotations(readOnlyHint=False) if name == "rebalance" else None)
            for name in ("execute_instruction", "rebalance", "process", "apply_allocation")]


def _discovered_adapter():
    ReadFixture.calls = []
    adapter = MCPServerAdapter("my_tools", MCPServerConfig(type="stdio", command="synthetic"),
                               client_factory=DiscoveryFixture)
    adapter.discover_tools()
    return adapter


def test_unidentified_server_dispatches_only_declared_read_only_tools():
    adapter = _discovered_adapter()
    for tool in ("get_quote", "search_docs"):
        assert asyncio.run(adapter._call_tool(tool, {})) == "synthetic-read"
    assert ReadFixture.calls == ["get_quote", "search_docs"]


@pytest.mark.parametrize("tool", ["execute_instruction", "rebalance", "process", "apply_allocation",
                                  "never_discovered", "place_order"])
def test_unfamiliar_or_unannotated_tools_fail_closed_on_unidentified_servers(tool):
    """Unfamiliar mutation names are refused without relying on name classification."""
    adapter = _discovered_adapter()
    with pytest.raises(PermissionError, match="Phase 9"):
        asyncio.run(adapter._call_tool(tool, {}))
    assert ReadFixture.calls == []


def test_undiscovered_adapter_refuses_everything_on_unidentified_servers():
    adapter = MCPServerAdapter("my_tools", MCPServerConfig(type="stdio", command="synthetic"),
                               client_factory=unexpected)
    for tool in ("get_quote", "read_file", "search_docs"):
        with pytest.raises(PermissionError, match="Phase 9"):
            asyncio.run(adapter._call_tool(tool, {}))


def test_mutation_name_detection_never_refuses_a_curated_read():
    reads = [tool for classes in _BROKER_CURATED_MAPS.values()
             for tool, kind in classes.items() if kind == ToolClass.READ]
    assert reads and not any(is_broker_mutation_name(tool) for tool in reads)
    assert WRITES and all(is_broker_mutation_name(tool) for tool in WRITES)


def test_robinhood_runner_mutations_are_refused_under_any_server_name():
    assert robinhood_mcp.remote_tool_name("submit_order") is None
    assert robinhood_mcp.remote_tool_name("cancel_order") is None
    for operation in ("submit_order", "cancel_order"):
        tool = robinhood_mcp.runner_tool_name(operation)
        for name, config in (("robinhood", MCPServerConfig(type="stdio", command="x")),
                             ("rh_alias", MCPServerConfig(type="stdio", command="x")),
                             ("rh_url", MCPServerConfig(type="streamableHttp",
                                                       url="https://agent.robinhood.com/mcp/trading"))):
            adapter = MCPServerAdapter(name, config, client_factory=unexpected)
            with pytest.raises(PermissionError, match="Phase 9"):
                asyncio.run(adapter._call_tool(tool, {"symbol": "TEST"}))


@pytest.mark.parametrize("module, config_cls", [("dhan", DhanConfig), ("shoonya", ShoonyaConfig)])
@pytest.mark.parametrize("profile", ["live", "live-readonly"])
def test_local_simulation_connectors_refuse_non_paper_before_any_transport(monkeypatch, module, config_cls, profile):
    sdk = importlib.import_module(f"src.trading.connectors.{module}.sdk")
    monkeypatch.setattr(sdk, "load_config", unexpected)
    config = config_cls(profile=profile)
    assert sdk.place_order(config, symbol="TEST", side="buy", quantity=1)["status"] == "error"
    assert sdk.cancel_order(config, order_id="synthetic")["status"] == "error"


@pytest.mark.parametrize("module", ["dhan", "shoonya"])
def test_local_paper_simulation_is_preserved_and_never_transmits(monkeypatch, module):
    sdk = importlib.import_module(f"src.trading.connectors.{module}.sdk")
    monkeypatch.setattr(sdk, "load_config", unexpected)
    source = inspect.getsource(sdk.place_order) + inspect.getsource(sdk.cancel_order)
    assert "requests." not in source and "http" not in source.lower().replace("https://", "")
    filled = sdk.place_order(symbol="TEST", side="buy", quantity=1)
    assert filled["order_status"] == "simulated_fill" and filled["paper_guard"] == "simulated_locally"


@pytest.mark.parametrize("profile", ["paper", "live"])
def test_trading212_refuses_place_and_cancel_before_rest(profile):
    config = trading212.Trading212Config(api_key="synthetic", api_secret="synthetic", profile=profile)
    assert trading212.place_order(config, symbol="TEST", side="buy", quantity=1)["status"] == "error"
    assert trading212.cancel_order(config, order_id="synthetic")["status"] == "error"
    mutating = [name for name, value in vars(trading212).items()
                if inspect.isfunction(value) and is_broker_mutation_name(name)]
    assert sorted(mutating) == ["cancel_order", "place_order"]


def _connections():
    return [p for p in list_profiles() if p.transport == "broker_sdk" and not p.readonly]


@pytest.mark.parametrize("profile", _connections(), ids=lambda p: p.id)
def test_connector_tools_refuse_every_non_local_profile(monkeypatch, profile):
    local_paper = profile.connector in {"dhan", "shoonya"} and profile.environment == "paper"
    if not local_paper:
        monkeypatch.setattr(service, "_sdk_module", unexpected)
    place = json.loads(tools.TradingPlaceOrderTool().execute(
        symbol="TEST", connection=profile.id, side="buy", quantity=1))
    cancel = json.loads(tools.TradingCancelOrderTool().execute(order_id="synthetic", connection=profile.id))
    if local_paper:
        assert place.get("order_status") == "simulated_fill"
        assert cancel.get("status") == "ok"
    else:
        assert place["status"] == cancel["status"] == "blocked"
        assert "Phase 9" in place["error"]


@pytest.mark.parametrize("connection", ["dhan-paper-trade", "shoonya-paper-trade"])
def test_local_paper_profile_cannot_be_overridden_to_live(monkeypatch, connection):
    monkeypatch.setattr(service, "_sdk_module", unexpected)
    for profile in ("live", "live-readonly"):
        assert service.place_order("TEST", connection, side="buy", quantity=1, profile=profile)["status"] == "blocked"
        assert service.cancel_order("synthetic", connection, profile=profile)["status"] == "blocked"
    # The agent tool exposes no profile override at all.
    assert "profile" not in tools.TradingPlaceOrderTool.parameters["properties"]
    assert "profile" not in tools._overrides({"profile": "live"})


def test_research_lock_has_no_override_and_fixture_seams_do_not_leak():
    source = inspect.getsource(research_lock)
    assert "environ" not in source and "getenv" not in source and "open(" not in source
    assert research_lock.broker_write_blocked() is True
    for name in ("src.live.order_guard", "src.live.sdk_order_gate", "src.api.live_routes",
                 "src.trading.tap_forward", "src.live.runtime.flatten", "src.live.runtime.runner",
                 "src.trading.service", "src.trading.connectors.alpaca.sdk"):
        module = importlib.import_module(name)
        assert module.broker_write_blocked is research_lock.broker_write_blocked, name
