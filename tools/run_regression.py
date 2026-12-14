"""Run disjoint pytest lanes in fresh environments and retain per-lane logs."""

import argparse
import os
from pathlib import Path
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
    "agent/tests", "autotrader/tests", "tools/test_ci_env_var_gate.py",
    "autotrader/research_dev/phase1c4/tests", "autotrader/research_dev/phase1c4/final/tests",
    "autotrader/research_dev/phase1c5/tests", "marketdata_live/tests", "livetrader/tests",
)
LANES = {
    "offline": ("offline", OFFLINE, (*LOOPBACK, *NUMERIC, *QUALIFICATION)),
    "numeric": ("numeric", NUMERIC, ()),
    "loopback": ("loopback", LOOPBACK, ()),
    "qualification": ("offline", QUALIFICATION, ()),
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
        with (output / f"{name}.log").open("w") as log:
            return subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("lanes", nargs="*", choices=tuple(LANES), default=None)
    parser.add_argument("--cache", choices=("0", "1"), default="0")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    codes = {name: run(name, args.output.resolve(), args.cache) for name in args.lanes or LANES}
    print(codes)
    return int(any(codes.values()))


if __name__ == "__main__":
    raise SystemExit(main())
