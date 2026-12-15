"""Run disjoint pytest lanes in fresh environments and retain per-lane logs."""

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = (
    "agent/tests/test_mcp_server_http_transport.py",
    "agent/tests/test_mcp_sse_integration.py",
    "agent/tests/test_mcp_streamable_http_integration.py",
)
NUMERIC = ("agent/tests/test_url_target_security.py",)
QUALIFICATION = tuple(
    f"autotrader/tests/{name}.py" for name in (
        "test_validation_custody", "test_frozen_identity", "test_acquisition_policy",
        "test_acquisition_batch", "test_treasury_archive", "test_phase2a0",
    )
)
OFFLINE = (
    "agent/tests", "autotrader/tests", "tools/test_ci_env_var_gate.py", "tools/test_regression_network.py",
    "autotrader/research_dev/phase1c4/tests", "autotrader/research_dev/phase1c4/final/tests",
    "autotrader/research_dev/phase1c5/tests", "marketdata_live/tests", "livetrader/tests",
)
LANES = {
    "offline": ("offline", OFFLINE, (*LOOPBACK, *NUMERIC, *QUALIFICATION)),
    "numeric": ("numeric", NUMERIC, ()),
    "loopback": ("loopback", LOOPBACK, ()),
    "qualification": ("kernel-deny-ip", QUALIFICATION, ()),
}


def run(name, output, cache):
    network, paths, excludes = LANES[name]
    with tempfile.TemporaryDirectory(prefix=f"{name}-", dir=output) as home:
        env = {
            "HOME": home, "USERPROFILE": home, "PATH": "/usr/bin:/bin",
            "PYTHONPATH": os.pathsep.join(map(str, (ROOT / "tools/regression_runtime", ROOT, ROOT / "agent"))),
            "PYTHONDONTWRITEBYTECODE": "1", "AUTOTRADER_LLM_DISABLE": "1",
            "OPENBLAS_NUM_THREADS": "1", "VIBE_TEST_NETWORK": network,
            "VIBE_TRADING_DATA_CACHE": cache,
        }
        command = [
            sys.executable, "-c",
            "import os,sys; "
            "assert sys._vibe_regression_lane == os.environ['VIBE_TEST_NETWORK']; "
            "import pytest; raise SystemExit(pytest.main(sys.argv[1:]))",
            "-vv", "--tb=short", "-o", "console_output_style=classic",
            *(f"--ignore={path}" for path in excludes), *paths,
        ]
        if name == "qualification":
            # Signed replay measures importable startup hooks. Use kernel socket
            # denial inherited by children without adding an interpreter hook.
            env["PYTHONPATH"] = os.pathsep.join(map(str, (ROOT, ROOT / "agent")))
            command[1:3] = [
                "-c", "import runpy,sys; runpy.run_path(sys.argv.pop(1), run_name='__main__')",
                str(ROOT / "tools/regression_runtime/deny_ip_sockets.py"),
            ]
        with (output / f"{name}.log").open("w") as log:
            return subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT).returncode


def record_environment(output, cache):
    lock = ROOT / "requirements-lock.txt"
    discrepancies = []
    for package, expected in re.findall(r"^([\w.-]+)==([^\s;]+)", lock.read_text(), re.M):
        try:
            observed = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            observed = None
        if observed != expected:
            discrepancies.append({"package": package, "locked": expected, "installed": observed})
    manifest = {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "python": sys.version,
        "python_executable": sys.executable,
        "platform": sys.platform,
        "lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest(),
        "lock_discrepancies": discrepancies,
        "loader_cache_default": cache,
        "openblas_num_threads": 1,
        "lanes": LANES,
    }
    (output / "test-environment.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return discrepancies


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("lanes", nargs="*", choices=tuple(LANES), default=None)
    parser.add_argument("--cache", choices=("0", "1"), default="0")
    parser.add_argument("--require-lock", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if record_environment(args.output, args.cache) and args.require_lock:
        parser.exit(2, "Dependency versions differ from the repository lock; see test-environment.json.\n")
    codes = {name: run(name, args.output.resolve(), args.cache) for name in args.lanes or LANES}
    print(codes)
    return int(any(codes.values()))


if __name__ == "__main__":
    raise SystemExit(main())
