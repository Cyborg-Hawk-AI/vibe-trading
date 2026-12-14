"""Python socket guard for the regression runner and its fixture subprocesses."""

import ipaddress
import os
import socket
import sys

lane = os.environ.get("VIBE_TEST_NETWORK", "offline")
if lane not in {"offline", "numeric", "loopback"}:
    # Python reports ordinary sitecustomize exceptions and continues startup.
    raise SystemExit("Invalid regression network lane")


def literal(host):
    if lane == "loopback" and host in {"localhost", b"localhost"}:
        host = "127.0.0.1"
    if isinstance(host, bytes):
        host = host.decode("ascii")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise PermissionError("Regression lane requires a numeric address") from None
    if lane == "loopback" and not address.is_loopback:
        raise PermissionError("Regression lane forbids non-loopback addresses")
    return str(address)


resolve = socket.getaddrinfo


def resolve_literal(host, port, family=0, type=0, proto=0, flags=0):
    if lane == "offline":
        raise PermissionError("DNS blocked by offline regression lane")
    return resolve(literal(host), port, family, type, proto, flags | socket.AI_NUMERICHOST)


def enforce(event, args):
    if event in {"socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo"}:
        raise PermissionError("Name resolution blocked by regression lane")
    if event == "socket.getaddrinfo":
        if lane == "offline":
            raise PermissionError("DNS blocked by offline regression lane")
        literal(args[0])
    if event == "socket.__new__" and lane != "loopback":
        if args[1] not in {socket.AF_UNIX, -1}:
            raise PermissionError("IP sockets blocked by regression lane")
    if event in {"socket.bind", "socket.connect", "socket.sendto", "socket.sendmsg"}:
        sock, address = args
        if sock.family == socket.AF_UNIX:
            raise PermissionError("Named Unix socket operation blocked by regression lane")
        if lane != "loopback" or not isinstance(address, tuple):
            raise PermissionError("IP network operation blocked by regression lane")
        # The kernel receives the original address, so names cannot reach it.
        literal(address[0])
        if address[0] == "localhost":
            raise PermissionError("Socket operations require a numeric loopback address")


socket.getaddrinfo = resolve_literal
sys.addaudithook(enforce)
sys._vibe_regression_lane = lane
