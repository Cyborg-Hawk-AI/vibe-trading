"""One-command signing helper for the Phase 1C.5 chain (namespace vibe-trading-1c5). Not part of the locked digest.
Each command writes one record and signs it with the CALLER's own key on the caller's own machine; it never signs for
anyone else. Commands mirror Phase 1C.4: owner-designate, reviewer-approve, reviewer-commit, reviewer-reveal,
owner-budget."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

from autotrader.research_dev.phase1c5.final import authorization as auth, design

APPROVED_BUDGET = design.PROPOSED_BUDGET
ATTESTATION = ("I did not design, implement, run or tune Phase 1C.5 methods or code, I have no stake in the outcome, "
               "and I will not share the seed before the lock commit exists.")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _sign(path: Path, record: dict, key: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    sig = path.with_name(path.name + ".sig")
    if sig.exists():
        sig.unlink()
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", auth.NAMESPACE, str(path)], check=True)
    print(f"wrote and signed {path} (+ .sig)")


def _pub(path: Path) -> str:
    p = path if str(path).endswith(".pub") else Path(str(path) + ".pub")
    return " ".join(p.read_text().split()[:2])


def main(argv=None, root: Path = auth.ROOT) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--auth-dir", type=Path, default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("owner-designate")
    for f in ("--key", "--owner-principal", "--reviewer-principal", "--reviewer-name", "--reviewer-pubkey"):
        d.add_argument(f, required=True)
    d.add_argument("--exclude", nargs="*", default=[])
    r = sub.add_parser("reviewer-approve")
    r.add_argument("--key", required=True)
    r.add_argument("--principal", required=True)
    r.add_argument("--notes", default="")
    r.add_argument("--i-attest", action="store_true")
    for name in ("reviewer-commit", "reviewer-reveal"):
        s = sub.add_parser(name)
        s.add_argument("--key", required=True)
        s.add_argument("--seed-file", required=True)
        if name == "reviewer-reveal":
            s.add_argument("--lock-commit", required=True)
    b = sub.add_parser("owner-budget")
    b.add_argument("--key", required=True)
    b.add_argument("--lock-commit", required=True)
    b.add_argument("--output", required=True, type=Path)
    b.add_argument("--valid-days", type=int, default=7)
    a = p.parse_args(argv)
    A = a.auth_dir or auth.AUTH
    key = Path(a.key).expanduser()
    if a.cmd == "owner-designate":
        rk, ok = _pub(Path(a.reviewer_pubkey).expanduser()), _pub(key)
        if rk == ok:
            sys.exit("Reviewer key equals owner key: refused")
        A.mkdir(parents=True, exist_ok=True)
        (A / "allowed_signers").write_text(f'{a.owner_principal} namespaces="{auth.NAMESPACE}" {ok}\n'
                                           f'{a.reviewer_principal} namespaces="{auth.NAMESPACE}" {rk}\n')
        _sign(A / "designation.json", {
            "schema": "1c5-designation/1", "owner_principal": a.owner_principal,
            "reviewer_principal": a.reviewer_principal, "reviewer_name": a.reviewer_name,
            "reviewer_key_fingerprint": auth.fingerprint(rk),
            "excluded_from_review": ["claude", "codex", a.owner_principal, *a.exclude],
            "scope": "Independent review and seed supply for the Phase 1C.5 confirmation (C5-A, C5-B1, C5-B2, C5-C)",
            "designated_at": _now()}, key)
    elif a.cmd == "reviewer-approve":
        if not a.i_attest:
            sys.exit(f"Pass --i-attest to affirm: {ATTESTATION}")
        _sign(A / "approval.json", {
            "schema": "1c5-approval/1", "decision": "approve", "reviewer_principal": a.principal,
            "implementation_commit": auth._git("rev-parse", "HEAD", root=root),
            "protocol_sha256": auth.protocol_sha256(root), "implementation_digest": auth.implementation_digest(root),
            "matrix_digest": design.matrix_digest(), "independence_attestation": ATTESTATION,
            "review_notes": a.notes, "approved_at": _now()}, key)
    elif a.cmd == "reviewer-commit":
        seed_file = Path(a.seed_file).expanduser()
        if seed_file.exists():
            sys.exit(f"{seed_file} exists: refusing to overwrite a seed")
        seed, salt = secrets.randbits(63), secrets.token_hex(16)
        with os.fdopen(os.open(seed_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
            json.dump({"seed": seed, "salt_hex": salt}, fh)
        _sign(A / "seed_commitment.json", {"schema": "1c5-seed-commitment/1",
                                           "commitment_sha256": auth.seed_commitment(seed, salt),
                                           "algorithm": 'sha256(f"{seed}:{salt_hex}")', "published_at": _now()}, key)
        print(f"SECRET seed saved to {seed_file} (mode 600). Share nothing until the lock commit exists.")
    elif a.cmd == "reviewer-reveal":
        secret = json.loads(Path(a.seed_file).expanduser().read_text())
        if auth.seed_commitment(secret["seed"], secret["salt_hex"]) != json.loads((A / "lock.json").read_text())[
                "commitment_sha256"]:
            sys.exit("Seed file does not match the locked commitment")
        _sign(A / "seed_reveal.json", {"schema": "1c5-seed-reveal/1", "seed": secret["seed"],
                                       "salt_hex": secret["salt_hex"], "lock_commit": a.lock_commit,
                                       "revealed_at": _now()}, key)
    else:
        until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=a.valid_days)
        _sign(A / "budget_authorization.json", {
            "schema": "1c5-budget/2", "lock_commit": a.lock_commit, **APPROVED_BUDGET,
            "output_sha256": auth.output_digest(a.output),
            "location": "local WSL2 machine of the owner; no cloud, no paid service",
            "valid_until": until.replace(microsecond=0).isoformat()}, key)
    return 0


if __name__ == "__main__":
    sys.exit(main())
