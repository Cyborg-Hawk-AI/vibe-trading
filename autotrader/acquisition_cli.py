"""Offline validation of a signed acquisition plan and research registration."""
import argparse
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from autotrader.acquisition_policy import Acquisition, parse_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["validate-plan"])
    parser.add_argument("--offline", required=True, action="store_true")
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--authority-key", required=True, type=Path, help="Pinned 32-byte Ed25519 public key")
    parser.add_argument("--caller", required=True)
    args = parser.parse_args()
    plan = parse_json(args.plan.read_bytes())
    # The trust root is supplied by the isolated operator, never by the plan.
    key = Ed25519PublicKey.from_public_bytes(args.authority_key.read_bytes())
    permit = Acquisition.authorize(key, plan["authorization"], args.caller, plan["registration"])
    print(json.dumps({"status": "validated_offline", "authorization_id": permit.authorization_id,
                      "eligibility": "synthetic_diagnostic_only"}))


if __name__ == "__main__":
    main()
