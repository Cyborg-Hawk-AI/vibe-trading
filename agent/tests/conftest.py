"""Shared fixtures and sys.path setup for all tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Ensure agent/ is on sys.path so imports like `backtest.*` and `src.*` work.
AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


@pytest.fixture(autouse=True)
def _reset_env_config():
    """Clear the cached EnvConfig before each test so monkeypatch.setenv works."""
    from src.config.accessor import reset_env_config
    reset_env_config()
    yield
    reset_env_config()


@pytest.fixture(autouse=True)
def _isolate_loader_cache(request, monkeypatch, tmp_path):
    """Keep cache hits within each mocked provider case, even with caching enabled."""
    if request.path.stem.endswith("_loader"):
        monkeypatch.setenv("VIBE_TRADING_DATA_CACHE_ROOT", str(tmp_path / "loader-cache"))


@pytest.fixture
def synthetic_dates_in_protected_window(monkeypatch):
    """Run loader unit tests whose synthetic fixtures predate the protected-date boundary.

    The production loader boundary is asserted to refuse protected dates first.
    Only the registry wrapper's two checks are then relaxed for this test; the
    fixtures contain generated bars, never provider data. Native boundary tests
    never use this fixture.
    """
    from backtest import research_access

    with pytest.raises(PermissionError):
        research_access.require_unprotected_request("2026-01-01", "2026-01-02")
    monkeypatch.setattr(research_access, "require_unprotected_request", lambda *_: None)
    monkeypatch.setattr(research_access, "require_unprotected_frames", lambda data: data)


@pytest.fixture
def legacy_broker_simulation(request, monkeypatch, tmp_path):
    """Exercise dormant broker contracts with offline doubles only.

    The production research lock is asserted before replacing narrowly scoped
    test seams. Native research-lock tests never use this fixture.
    """
    import importlib
    import socket

    from pytest_socket import disable_socket
    from src.live import research_lock

    assert research_lock.broker_write_blocked() is True
    monkeypatch.setattr(socket, "socket", socket.socket)
    disable_socket(allow_unix_socket=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    modules = {
        "test_advisory.py": ("src.live.order_guard", "src.live.sdk_order_gate"),
        "test_enforcement_l6.py": ("src.live.order_guard",),
        "test_killswitch_blocks_orders.py": ("src.live.order_guard",),
        "test_longbridge_runtime.py": ("src.api.live_routes",),
        "test_security_auth_api.py": ("src.api.live_routes",),

        "test_alpaca_tap_routing.py": ("src.trading.connectors.alpaca.sdk", "src.live.sdk_order_gate"),
        "test_api_live_runtime.py": ("src.api.live_routes",),
        "test_mandate_enforcement.py": ("src.live.order_guard",),
        "test_runtime_flatten.py": ("src.live.runtime.flatten",),
        "test_runtime_runner.py": ("src.live.runtime.runner",),
        "test_sdk_order_gate.py": (
            "src.live.sdk_order_gate", "src.trading.service",
            *(f"src.trading.connectors.{broker}.sdk"
              for broker in ("alpaca", "binance", "futu", "longbridge", "okx", "tiger")),
        ),
        "test_tap_forward.py": ("src.trading.tap_forward",),
    }
    for name in modules[request.path.name]:
        monkeypatch.setattr(importlib.import_module(name), "broker_write_blocked", lambda: False)
