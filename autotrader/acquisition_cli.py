"""Validate signed plans or run an approved Treasury plan on a dedicated worker."""
import argparse
import json
import os
import stat
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from autotrader.acquisition_policy import Acquisition, parse_json
from autotrader.treasury_archive import TreasuryHTTPS

WORKER_CONFIG = Path("/etc/vibe-treasury-worker.json")


def worker_policy():
    """The operator provisions policy outside the developer's writable workspace."""
    fd = os.open(WORKER_CONFIG, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if info.st_uid != 0 or info.st_mode & 0o022 or not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
            raise PermissionError("Expected a small root-owned, non-writable worker policy")
        policy = parse_json(source.read(4097))
    if (set(policy) != {"uid", "caller", "authority_public_hex", "approved_ipv4", "database"}
            or type(policy["uid"]) is not int or policy["uid"] <= 0
            or os.getuid() != policy["uid"] or os.geteuid() != policy["uid"]):
        raise PermissionError("Run only under the independently provisioned acquisition identity")
    return policy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    validation = commands.add_parser("validate-plan")
    validation.add_argument("--offline", required=True, action="store_true")
    validation.add_argument("--plan", required=True, type=Path)
    validation.add_argument("--authority-key", required=True, type=Path, help="Pinned 32-byte Ed25519 public key")
    validation.add_argument("--caller", required=True)
    worker = commands.add_parser("run-treasury")
    worker.add_argument("--plan", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "validate-plan":
        key = Ed25519PublicKey.from_public_bytes(args.authority_key.read_bytes())
        plan = parse_json(args.plan.read_bytes())
        permit = Acquisition.authorize(key, plan["authorization"], args.caller, plan["registration"])
        print(json.dumps({"status": "validated_offline", "authorization_id": permit.authorization_id,
                          "eligibility": ("synthetic_diagnostic_only" if permit.provider == "synthetic"
                                          else "historical_retrospective_diagnostic_only")}))
        return

    policy = worker_policy()
    authority = Ed25519PublicKey.from_public_bytes(bytes.fromhex(policy["authority_public_hex"]))
    plan = parse_json(args.plan.read_bytes())
    authorization, registration = plan["authorization"], plan["registration"]
    caller = policy["caller"]
    permit = Acquisition.authorize(authority, authorization, caller, registration)
    if (permit.provider != "us_treasury" or permit.max_requests != 1
            or permit.max_rows > 4096 or permit.max_bytes > 4 * 1024 * 1024):
        raise PermissionError("Only a single fixed Treasury object within pilot budget is supported")
    store = Acquisition(Path(policy["database"]), authority, TreasuryHTTPS(policy["approved_ipv4"], permit.source_object))
    store.fetch(authorization, caller, registration, window=permit.window,
                max_rows=permit.max_rows, max_bytes=permit.max_bytes)
    manifest = store.promote(authorization, caller, registration)
    store.verify(manifest)
    print(json.dumps(manifest, sort_keys=True))


if __name__ == "__main__":
    main()
