"""Explicit candidate selection and independent, offline validation."""

from __future__ import annotations

import argparse

from autotrader.bootstrap import ensure_agent_path
from autotrader.registry import Registry

ensure_agent_path()


from backtest.research_access import PROTECTED_DATA_DISABLED  # noqa: E402

def validate_candidate(registry: Registry, candidate_id: str, snapshot: str) -> dict:
    """Deny protected validation until its access protocol is available."""
    raise PermissionError(PROTECTED_DATA_DISABLED)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", help="SQLite registry used for training")
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze", help="Freeze a selected training trial")
    freeze.add_argument("trial_id", type=int)
    validate = commands.add_parser("validate", help="Evaluate a frozen candidate")
    validate.add_argument("candidate_id")
    validate.add_argument("--snapshot", required=True, help="Offline validation snapshot base name")
    args = parser.parse_args()
    if args.command == "validate":
        parser.error(PROTECTED_DATA_DISABLED)
    registry = Registry(args.registry)
    try:
        print(registry.freeze_candidate(args.trial_id))
    finally:
        registry.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
