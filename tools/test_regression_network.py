"""Exercise network-lane policy in fresh Python interpreters."""

from pathlib import Path
import subprocess
import sys

import pytest

BOOTSTRAP = Path(__file__).resolve().parent / "regression_runtime"
PROBE = """
import os
import socket
import sys

lane = os.environ["VIBE_TEST_NETWORK"]
assert sys._vibe_regression_lane == lane


def denied(call, *args):
    try:
        call(*args)
    except PermissionError:
        return
    raise AssertionError("network operation unexpectedly permitted")


denied(socket.getaddrinfo, "external.invalid", 443)
if lane == "offline":
    denied(socket.getaddrinfo, "127.0.0.1", 80)
else:
    assert socket.getaddrinfo("127.0.0.1", 80)
if lane == "loopback":
    with socket.socket() as sock:
        denied(sock.connect, ("192.0.2.1", 443))
        denied(sock.bind, ("0.0.0.0", 0))
        sock.bind(("127.0.0.1", 0))
else:
    denied(socket.socket)
with socket.socket(socket.AF_UNIX) as sock:
    denied(sock.connect, "/test-fixture/must-not-connect.sock")
"""


@pytest.mark.parametrize("lane", ["offline", "numeric", "loopback"])
def test_network_lane_denies_unauthorized_operations(lane):
    subprocess.run(
        [sys.executable, "-c", PROBE],
        env={"PYTHONPATH": str(BOOTSTRAP), "VIBE_TEST_NETWORK": lane, "PYTHONDONTWRITEBYTECODE": "1"},
        check=True, timeout=10,
    )
