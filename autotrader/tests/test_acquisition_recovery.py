"""Regression tests for the 2026-12-15 acquisition failures (credential forwarding, crypto hourly pagination)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from autotrader.acquisition_batch import ADAPTERS, BatchObject

REPO = Path(__file__).resolve().parents[2]


def _shim():
    text = (REPO / "ops/acquisition/run-batch.sh").read_text()
    m = re.search(r"CMD=\(/bin/sh -c '([^']+)' vibe-acq-worker", text)
    assert m, "run-batch.sh must run the worker through the credential-forwarding env -i shim"
    return m[1]


def test_shim_clears_environment_but_forwards_systemd_credentials():
    if not shutil.which("systemd-run") or subprocess.run(["systemctl", "--user", "is-system-running"],
                                                          capture_output=True).returncode not in (0, 1):
        pytest.skip("no systemd user manager")
    probe = 'import json, os; d = os.environ.get("CREDENTIALS_DIRECTORY"); ' \
            'print(json.dumps([sorted(os.environ), open(d + "/k").read().strip() if d else None]))'
    cred = Path(__file__).parent / ".cred-probe"
    try:
        cred.write_text("dummy-value-1234\n")
        cred.chmod(0o600)
        base = ["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect", "-E", "LEAK=1"]
        cmd = ["/bin/sh", "-c", _shim(), "vibe-acq-worker", "/usr/bin/python3", "-I", "-B", "-c", probe]
        with_cred = subprocess.run(base + [f"--property=LoadCredential=k:{cred}"] + cmd, capture_output=True, text=True)
        without = subprocess.run(base + cmd, capture_output=True, text=True)
    finally:
        cred.unlink(missing_ok=True)
    if with_cred.returncode:
        pytest.skip(f"user units unavailable: {with_cred.stderr[:200]}")
    env, secret = json.loads(with_cred.stdout)
    assert secret == "dummy-value-1234"
    assert set(env) <= {"CREDENTIALS_DIRECTORY", "PATH", "PYTHONDONTWRITEBYTECODE", "LC_CTYPE"} and "LEAK" not in env
    env, secret = json.loads(without.stdout)
    assert secret is None and "CREDENTIALS_DIRECTORY" not in env


def _builder_function(name, **namespace):
    """Execute one builder function from build_proposals.py without running the module (which builds over the network)."""
    text = (REPO / "ops/acquisition/build_proposals.py").read_text()
    body = text[text.index(f"def {name}():"):]
    body = body[:re.search(r"\n(?=def |[A-Z_]+ = )", body[1:]).start() + 1]
    exec(body, namespace)  # noqa: S102 - repository source under test
    return namespace[name]


def test_crypto_b2_hourly_objects_are_single_week_and_pass_the_adapter_check():
    text = (REPO / "ops/acquisition/build_proposals.py").read_text()
    symbols = eval(text.split("ALPACA_SYMBOLS = ")[1].split("]")[0] + "]")  # noqa: S307 - literal list
    captured = {}
    alpaca = _builder_function("alpaca", ALPACA_SYMBOLS=symbols, LICENSES=Path("/x"), ipv4=lambda h: ("192.0.2.1",),
                               proposal=lambda bid, *a, **k: captured.update(batch_id=bid, objects=a[4]))
    alpaca()
    assert captured["batch_id"] == "alpaca-crypto-2021-2023-b2"
    objs = [BatchObject.model_validate(o) for o in captured["objects"]]
    assert len(objs) == 24 * 157 and len({o.object_id for o in objs}) == len(objs)
    for o in objs:
        ADAPTERS[o.adapter].check(o)
        assert (o.window.end - o.window.start).days <= 7 and "timeframe=1Hour" in o.url
    for sym in {o.instruments[0] for o in objs}:   # contiguous, complete coverage per symbol
        w = sorted((o.window.start, o.window.end) for o in objs if o.instruments[0] == sym)
        assert all(a[1] == b[0] for a, b in zip(w, w[1:]))
        assert w[0][0].isoformat().startswith("2021-01-01") and w[-1][1].isoformat().startswith("2024-01-01")


def test_stock_and_databento_retries_use_fresh_batch_ids():
    text = (REPO / "ops/acquisition/build_proposals.py").read_text()
    assert '"alpaca-stocks-2016-2023-b2"' in text and '"databento-equities-b2"' in text
    stocks = text[text.index("def alpaca_stocks():"):text.index("BEA_TABLES")]
    assert '"1Hour"' not in stocks.split("spans = ")[1].split("\n")[0]
