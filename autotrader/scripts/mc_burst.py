"""Phase 1C.3 Monte Carlo spot-burst orchestrator.

Runs the frozen confirmation matrix (360 cells x 35,000 trials, ~103 CPU-hr)
to completion on a fleet of AWS spot instances, from the ``phase1c3-locked``
commit only, with a recorded master seed, then merges cell results back and
independently re-derives the acceptance assessments.

Self-contained: does NOT touch the governance-frozen ``aws_burst.py``.

The runner enforces a git lock (HEAD^ == implementation_commit, clean tree,
protocol sha, runtime fingerprint). To satisfy it on a bare node we ship the
full git repo (with .git), clone it locally, and check out the real
``phase1c3-locked`` tag so the parent hash is genuine.

Local CLI:

    python -m autotrader.scripts.mc_burst push      # repo bundle -> S3
    python -m autotrader.scripts.mc_burst launch    # launch N spot nodes
    python -m autotrader.scripts.mc_burst status    # instance + budget state
    python -m autotrader.scripts.mc_burst merge     # S3 cells -> local + assess
    python -m autotrader.scripts.mc_burst run       # push+launch (--wait merges)

Cost guardrail: refuses to launch when the ``vibe-trading-compute`` budget is
past --max-budget-pct; every node self-terminates after its shard (hard 3h
timeout). Target total spend for the full run is well under $15.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import subprocess
import sys
import time
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "autotrader" / "state"
FROZEN_TAG = "phase1c3-locked"
BUCKET = "vibe-trading-ga-465768367549"
REGION = "us-east-1"
ACCOUNT = "465768367549"
BUDGET_NAME = "vibe-trading-compute"
INSTANCE_PROFILE = "vibe-trading-ga-profile"
DEFAULT_INSTANCE = "c7i.24xlarge"              # 96 vCPU / 192 GiB
AMI_SSM_PARAM = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
TAGS = [{"Key": "project", "Value": "vibe-trading"}, {"Key": "role", "Value": "mc-1c3"}]
S3_BUNDLE = "mc-1c3/code/repo.bundle"
S3_RESULTS = "mc-1c3/results"
N_CELLS = 360

logger = logging.getLogger("autotrader.mc_burst")


def _session():
    return boto3.Session(region_name=REGION)


def _master_seed() -> int:
    p = STATE / "phase1c3_master_seed.txt"
    if not p.exists():
        raise SystemExit("master seed missing: generate autotrader/state/phase1c3_master_seed.txt first")
    return int(p.read_text().strip())


# ---------------------------------------------------------------------------
# push: git bundle (with .git) -> S3
# ---------------------------------------------------------------------------

def _build_bundle(dest: Path) -> Path:
    bundle = dest / "repo.bundle"
    if bundle.exists():
        bundle.unlink()
    # Single-branch clone: bundle the whole ref set so the frozen tag resolves.
    subprocess.check_call(
        ["git", "bundle", "create", str(bundle), "--all"],
        cwd=ROOT,
    )
    return bundle


def push() -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    bundle = _build_bundle(STATE)
    s3 = _session().client("s3")
    s3.upload_file(str(bundle), BUCKET, S3_BUNDLE)
    logger.info("pushed repo bundle -> s3://%s/%s (%d bytes)",
                BUCKET, S3_BUNDLE, bundle.stat().st_size)


# ---------------------------------------------------------------------------
# launch: spot nodes with self-terminating user-data
# ---------------------------------------------------------------------------

def _user_data(node_index: int, nodes: int, workers: int, seed: int) -> str:
    # Each cell is one OS process running a contiguous block of cells so that
    # `--start/--stride` sharding stays correct AND all vCPUs are used.
    #
    # With `nodes` machines x `workers` processes each, the global process id
    # p in [0, nodes*workers) owns cells p, p+nodes*workers, ... (stride =
    # nodes*workers). We launch `workers` such single-cell-stride drivers per
    # node; each driver walks its cells sequentially (a handful of cells each).
    procs = nodes * workers
    # NOTE on python: AL2023's `python3.12` package is 3.12.16, but the runtime
    # lock pins python == 3.12.14 exactly. Install uv and let it fetch the exact
    # cpython build, then build the venv from it (same as the local smoke).
    return f"""#!/bin/bash
exec > /var/log/mc-1c3.log 2>&1
set -x
upload_log() {{ aws s3 cp /var/log/mc-1c3.log s3://{BUCKET}/mc-1c3/logs/node-{node_index}.log || true; }}
trap upload_log EXIT
# AL2023 ships curl-minimal; installing curl conflicts. --allowerasing resolves it.
dnf install -y --allowerasing git curl tar gzip
mkdir -p /opt/vibe && cd /opt/vibe
aws s3 cp s3://{BUCKET}/{S3_BUNDLE} repo.bundle || {{ echo "BUNDLE DOWNLOAD FAILED"; exit 1; }}
git clone -q repo.bundle repo && cd repo || {{ echo "CLONE FAILED"; exit 1; }}
git checkout -q {FROZEN_TAG} || {{ echo "CHECKOUT FAILED"; exit 1; }}
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="/root/.local/bin:/root/.cargo/bin:$PATH"
uv venv --python cpython-3.12.14 .venv || {{ echo "VENV FAILED"; exit 1; }}
uv pip install --python .venv/bin/python numpy==2.2.6 scipy==1.18.1 pandas || {{ echo "PIP FAILED"; exit 1; }}
.venv/bin/python -c "import platform,numpy,scipy;print('runtime',platform.python_version(),numpy.__version__,scipy.__version__,platform.machine())"
mkdir -p /opt/vibe/results
# Restore prior checkpoints so the runner RESUMES instead of restarting cells.
aws s3 sync s3://{BUCKET}/{S3_RESULTS}/ /opt/vibe/results/ || true
echo "restored $(ls /opt/vibe/results/*.json 2>/dev/null | wc -l) prior cell checkpoints"
GLOBAL_PROCS={procs}
echo "node {node_index}/{nodes} seed {seed} procs $GLOBAL_PROCS start $(date -u +%FT%TZ) HEAD $(git rev-parse HEAD)"
run_shard() {{
  local w=$1
  local gstart=$(( {node_index} * {workers} + w ))
  timeout 3h .venv/bin/python -m autotrader.stats.confirmation_1c3 /opt/vibe/results \\
      --master-seed {seed} --start $gstart --stride $GLOBAL_PROCS
}}
# Incremental sync: stream cell checkpoints + log to S3 every 60s so progress
# is observable and partial work survives a spot reclaim or early death.
( while true; do
    aws s3 sync /opt/vibe/results s3://{BUCKET}/{S3_RESULTS}/ --exclude "*.running" || true
    tail -c 200000 /var/log/mc-1c3.log > /tmp/mc-log-tail.txt 2>/dev/null || true
    aws s3 cp /tmp/mc-log-tail.txt s3://{BUCKET}/mc-1c3/logs/node-{node_index}.log || true
    sleep 60
  done ) &
SYNCER=$!
pids=()
for w in $(seq 0 $(( {workers} - 1 )) ); do
  run_shard $w &
  pids+=($!)
done
fail=0
for p in "${{pids[@]}}"; do wait "$p" || fail=1; done
kill $SYNCER 2>/dev/null
# Final full sync (excluding in-progress .running markers).
aws s3 sync /opt/vibe/results s3://{BUCKET}/{S3_RESULTS}/ --exclude "*.running"
echo "node {node_index} uploaded (fail=$fail); terminating $(date -u +%FT%TZ)"
sync
shutdown -h now
"""


def _budget_spend_pct() -> float | None:
    try:
        resp = _session().client("budgets").describe_budget(
            AccountId=ACCOUNT, BudgetName=BUDGET_NAME
        )
        b = resp["Budget"]
        limit = float(b["BudgetLimit"]["Amount"])
        spend = float(b["CalculatedSpend"]["ActualSpend"]["Amount"])
        return 100.0 * spend / limit if limit > 0 else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("budget check failed (%s); proceeding", exc)
        return None


def launch(instance_type: str, nodes: int, workers: int, max_budget_pct: float) -> list[str]:
    pct = _budget_spend_pct()
    if pct is not None and pct >= max_budget_pct:
        raise SystemExit(
            f"budget guard: {BUDGET_NAME} at {pct:.0f}% >= {max_budget_pct:.0f}% — refusing launch"
        )
    seed = _master_seed()
    ec2 = _session().client("ec2")
    ssm = _session().client("ssm")
    ami = ssm.get_parameter(Name=AMI_SSM_PARAM)["Parameter"]["Value"]
    iids = []
    for node in range(nodes):
        resp = ec2.run_instances(
            ImageId=ami,
            InstanceType=instance_type,
            MinCount=1,
            MaxCount=1,
            IamInstanceProfile={"Name": INSTANCE_PROFILE},
            InstanceMarketOptions={
                "MarketType": "spot",
                "SpotOptions": {"SpotInstanceType": "one-time"},
            },
            InstanceInitiatedShutdownBehavior="terminate",
            UserData=base64.b64encode(
                _user_data(node, nodes, workers, seed).encode()
            ).decode(),
            TagSpecifications=[{
                "ResourceType": "instance",
                "Tags": TAGS + [{"Key": "Name", "Value": f"vibe-trading-mc-1c3-{node}"}],
            }],
        )
        iid = resp["Instances"][0]["InstanceId"]
        iids.append(iid)
        logger.info("launched node %d/%d: %s (%s, spot)", node + 1, nodes, iid, instance_type)
    return iids


# ---------------------------------------------------------------------------
# status / merge
# ---------------------------------------------------------------------------

def status() -> dict:
    ec2 = _session().client("ec2")
    resp = ec2.describe_instances(
        Filters=[{"Name": "tag:project", "Values": ["vibe-trading"]},
                 {"Name": "instance-state-name",
                  "Values": ["pending", "running", "stopping", "stopped"]}]
    )
    instances = [
        {"id": i["InstanceId"], "type": i["InstanceType"],
         "state": i["State"]["Name"], "launched": str(i.get("LaunchTime"))}
        for r in resp["Reservations"] for i in r["Instances"]
    ]
    out = {"instances": instances, "budget_pct": _budget_spend_pct(),
           "cells_done": _count_s3_cells()}
    print(json.dumps(out, indent=2))
    return out


def _list_cell_keys() -> list[str]:
    s3 = _session().client("s3")
    keys, token = [], None
    while True:
        kw = {"Bucket": BUCKET, "Prefix": f"{S3_RESULTS}/"}
        if token:
            kw["ContinuationToken"] = token
        resp = s3.list_objects_v2(**kw)
        for o in resp.get("Contents", []):
            name = o["Key"].split("/")[-1]
            if name.endswith(".json") and name[:4].isdigit():
                keys.append(o["Key"])
        if resp.get("IsTruncated"):
            token = resp.get("NextContinuationToken")
        else:
            break
    return keys


def _count_s3_cells() -> int:
    # Cheap proxy for progress: number of distinct cell indices present in S3.
    # A cell file exists once its shard starts; completion is verified on merge.
    return len(_list_cell_keys())


def merge(out_dir: Path | None = None) -> dict:
    """Download all cell JSONs, re-derive assessments, write summary."""
    out_dir = out_dir or (STATE / "phase1c3_results")
    out_dir.mkdir(parents=True, exist_ok=True)
    s3 = _session().client("s3")
    keys = _list_cell_keys()
    for k in keys:
        s3.download_file(BUCKET, k, str(out_dir / k.split("/")[-1]))
    logger.info("downloaded %d cell files", len(keys))
    return _assess(out_dir)


def _assess(out_dir: Path) -> dict:
    """Independently re-derive acceptance for each completed cell."""
    sys.path.insert(0, str(ROOT))
    from autotrader.stats.confirmation_1c3 import assess  # noqa: E402

    cells = sorted(out_dir.glob("*.json"))
    complete, incomplete, failed = [], [], []
    prov = None
    for path in cells:
        try:
            state = json.loads(path.read_text())
        except json.JSONDecodeError:
            incomplete.append(path.name)
            continue
        spec = state["spec"]
        prov = prov or state.get("provenance")
        if state.get("next_replication") != spec["replications"]:
            incomplete.append(path.name)
            continue
        reassess = assess(spec, state["counts"])
        state["independent_assessment"] = reassess
        path.write_text(json.dumps(state, sort_keys=True, allow_nan=False))
        cell_fail = [k for k, v in reassess.items() if v.get("pass") is False]
        entry = {"cell": path.name, **spec}
        if cell_fail:
            entry["failed_endpoints"] = cell_fail
            failed.append(entry)
        else:
            complete.append(entry)
    summary = {
        "n_cell_files": len(cells),
        "n_complete": len(complete),
        "n_incomplete": len(incomplete),
        "n_failed": len(failed),
        "incomplete_cells": incomplete,
        "failed_cells": failed,
        "provenance": prov,
        "all_360_complete": len(cells) == N_CELLS and not incomplete,
    }
    (STATE / "phase1c3_summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False))
    logger.info("complete=%d incomplete=%d failed=%d",
                len(complete), len(incomplete), len(failed))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 1C.3 Monte Carlo spot burst")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("push")
    p_launch = sub.add_parser("launch")
    p_launch.add_argument("--instance-type", default=DEFAULT_INSTANCE)
    p_launch.add_argument("--nodes", type=int, default=2)
    p_launch.add_argument("--workers", type=int, default=96)
    p_launch.add_argument("--max-budget-pct", type=float, default=80.0)
    sub.add_parser("status")
    p_merge = sub.add_parser("merge")
    p_merge.add_argument("--out", type=Path, default=None)
    p_run = sub.add_parser("run")
    p_run.add_argument("--instance-type", default=DEFAULT_INSTANCE)
    p_run.add_argument("--nodes", type=int, default=2)
    p_run.add_argument("--workers", type=int, default=96)
    p_run.add_argument("--max-budget-pct", type=float, default=80.0)
    p_run.add_argument("--wait", action="store_true",
                       help="poll until all nodes terminate, then merge")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.cmd == "push":
        push()
    elif args.cmd == "launch":
        launch(args.instance_type, args.nodes, args.workers, args.max_budget_pct)
    elif args.cmd == "status":
        status()
    elif args.cmd == "merge":
        merge(args.out)
    elif args.cmd == "run":
        push()
        iids = launch(args.instance_type, args.nodes, args.workers, args.max_budget_pct)
        if args.wait:
            ec2 = _session().client("ec2")
            pending = set(iids)
            while pending:
                time.sleep(60)
                resp = ec2.describe_instances(InstanceIds=list(pending))
                for r in resp["Reservations"]:
                    for i in r["Instances"]:
                        state = i["State"]["Name"]
                        logger.info("node %s: %s | cells done: %d",
                                    i["InstanceId"], state, _count_s3_cells())
                        if state in ("terminated", "stopped"):
                            pending.discard(i["InstanceId"])
            time.sleep(30)
            merge()
    return 0


if __name__ == "__main__":
    sys.exit(main())
