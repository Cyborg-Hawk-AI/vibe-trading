"""One-command signing helper for the Phase 1C.4 authorization chain.

Each command writes one record in ``final/authorization/`` and signs it with the caller's own
SSH key (``ssh-keygen -Y sign``). The private key never leaves the signer's machine, and this
tool never signs for anyone else. It is not part of the locked implementation digest: it only
writes records, which ``authorization.verify_all`` checks independently.

  owner-designate   owner     allowed_signers + designation.json
  reviewer-approve  reviewer  approval.json (digests of the reviewer's own checkout)
  reviewer-commit   reviewer  seed_commitment.json; the secret seed is generated locally into --seed-file
  reviewer-reveal   reviewer  seed_reveal.json naming the lock commit
  owner-budget      owner     budget_authorization.json for the lock commit
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

from autotrader.research_dev.phase1c4.final import authorization as auth, design

APPROVED_BUDGET = {"cpu_seconds": 4200, "ram_mib": 512, "storage_mib": 100, "workers": 3, "usd": 0}
ATTESTATION = ("I did not design, implement, run or tune Phase 1C.4 methods or code, I have no stake in the outcome, "
               "and I will not share the seed before the lock commit exists.")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _write_and_sign(path: Path, record: dict, key: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    sig = path.with_name(path.name + ".sig")
    if sig.exists():
        sig.unlink()
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", auth.NAMESPACE, str(path)], check=True)
    print(f"wrote and signed {path} (+ .sig)")


def _pubkey(key: Path) -> str:
    pub = Path(str(key) + ".pub") if not str(key).endswith(".pub") else key
    return " ".join(pub.read_text().split()[:2])


def owner_designate(a, A: Path) -> None:
    reviewer_key = " ".join(Path(a.reviewer_pubkey).read_text().split()[:2])
    owner_key = _pubkey(Path(a.key))
    if reviewer_key == owner_key:
        sys.exit("Reviewer key equals owner key: refused")
    (A / "allowed_signers").parent.mkdir(parents=True, exist_ok=True)
    (A / "allowed_signers").write_text(f'{a.owner_principal} namespaces="{auth.NAMESPACE}" {owner_key}\n'
                                       f'{a.reviewer_principal} namespaces="{auth.NAMESPACE}" {reviewer_key}\n')
    _write_and_sign(A / "designation.json", {
        "schema": "1c4-designation/1", "owner_principal": a.owner_principal, "reviewer_principal": a.reviewer_principal,
        "reviewer_name": a.reviewer_name, "reviewer_github_login": a.reviewer_github,
        "reviewer_key_fingerprint": auth.fingerprint(reviewer_key),
        "excluded_from_review": ["claude", "codex", a.owner_principal, *a.exclude],
        "scope": "Independent review and seed supply for the Phase 1C.4 D2 confirmation (mean and Sharpe) only",
        "designated_at": _now()}, Path(a.key))


def reviewer_approve(a, A: Path, root: Path) -> None:
    if not a.i_attest:
        sys.exit(f"Pass --i-attest to affirm: {ATTESTATION}")
    _write_and_sign(A / "approval.json", {
        "schema": "1c4-approval/1", "decision": "approve", "reviewer_principal": a.principal,
        "implementation_commit": auth._git("rev-parse", "HEAD", root=root),
        "protocol_sha256": auth.protocol_sha256(root), "implementation_digest": auth.implementation_digest(root),
        "matrix_digest": design.matrix_digest(),
        "risks_accepted": ["ma_neg n=252/504 size and coverage near the feasible boundary",
                           "mean power ar_neg n=252 effect .10 development margin -.040 against oracle-.05",
                           "implementation is a reconstruction, not Codex commit 9a872509"],
        "independence_attestation": ATTESTATION, "review_notes": a.notes, "approved_at": _now()}, Path(a.key))


def reviewer_commit(a, A: Path) -> None:
    seed_file = Path(a.seed_file).expanduser()
    if seed_file.exists():
        sys.exit(f"{seed_file} exists: refusing to overwrite a seed")
    seed, salt = secrets.randbits(63), secrets.token_hex(16)
    fd = os.open(seed_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump({"seed": seed, "salt_hex": salt}, fh)
    _write_and_sign(A / "seed_commitment.json", {
        "schema": "1c4-seed-commitment/1", "commitment_sha256": auth.seed_commitment(seed, salt),
        "algorithm": 'sha256(f"{seed}:{salt_hex}")', "published_at": _now()}, Path(a.key))
    print(f"SECRET seed and salt saved to {seed_file} (mode 600). Do not share it until the lock commit exists.")


def reviewer_reveal(a, A: Path) -> None:
    secret = json.loads(Path(a.seed_file).expanduser().read_text())
    lock = json.loads((A / "lock.json").read_text())
    if auth.seed_commitment(secret["seed"], secret["salt_hex"]) != lock["commitment_sha256"]:
        sys.exit("Seed file does not match the locked commitment")
    _write_and_sign(A / "seed_reveal.json", {"schema": "1c4-seed-reveal/1", "seed": secret["seed"],
                                             "salt_hex": secret["salt_hex"], "lock_commit": a.lock_commit,
                                             "revealed_at": _now()}, Path(a.key))


def owner_budget(a, A: Path) -> None:
    until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=a.valid_days)
    _write_and_sign(A / "budget_authorization.json", {
        "schema": "1c4-budget/1", "lock_commit": a.lock_commit, **APPROVED_BUDGET,
        "location": "local WSL2 machine of the owner; no cloud, no paid service",
        "valid_until": until.replace(microsecond=0).isoformat()}, Path(a.key))


def main(argv=None, root: Path = auth.ROOT) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--auth-dir", type=Path, default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("owner-designate")
    for f in ("--key", "--owner-principal", "--reviewer-principal", "--reviewer-name", "--reviewer-github",
              "--reviewer-pubkey"):
        d.add_argument(f, required=True)
    d.add_argument("--exclude", nargs="*", default=[], help="other people who developed or ran Phase 1C.4")
    r = sub.add_parser("reviewer-approve")
    r.add_argument("--key", required=True)
    r.add_argument("--principal", required=True)
    r.add_argument("--notes", default="")
    r.add_argument("--i-attest", action="store_true")
    c = sub.add_parser("reviewer-commit")
    c.add_argument("--key", required=True)
    c.add_argument("--seed-file", required=True)
    v = sub.add_parser("reviewer-reveal")
    v.add_argument("--key", required=True)
    v.add_argument("--seed-file", required=True)
    v.add_argument("--lock-commit", required=True)
    b = sub.add_parser("owner-budget")
    b.add_argument("--key", required=True)
    b.add_argument("--lock-commit", required=True)
    b.add_argument("--valid-days", type=int, default=7)
    a = p.parse_args(argv)
    A = a.auth_dir or (root / "autotrader/research_dev/phase1c4/final/authorization")
    {"owner-designate": lambda: owner_designate(a, A), "reviewer-approve": lambda: reviewer_approve(a, A, root),
     "reviewer-commit": lambda: reviewer_commit(a, A), "reviewer-reveal": lambda: reviewer_reveal(a, A),
     "owner-budget": lambda: owner_budget(a, A)}[a.cmd]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
