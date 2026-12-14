"""Authorization chain for the Phase 1C.4 confirmation (fail-closed, offline-verifiable).

Signatures are OpenSSH signatures (``ssh-keygen -Y sign``) in namespace ``vibe-trading-1c4``.
They are verified against ``authorization/allowed_signers``, which holds exactly two
principals: the owner and the independent reviewer. Required order:

  1. designation.json         owner signs: names the reviewer principal and key fingerprint
  2. approval.json            reviewer signs: approves PROTOCOL.md + implementation digest/commit
  3. seed_commitment.json     reviewer signs: sha256("{seed}:{salt_hex}") published before the lock
  4. lock.json                ``python -m ...final.authorization lock`` writes it; committed = lock commit L
  5. seed_reveal.json         reviewer signs: seed, salt, and L (so the reveal provably follows L)
  6. budget_authorization.json owner signs: L and the CPU/RAM/storage/worker caps, USD 0

Nobody in the development or execution role may sign as reviewer; the runner refuses a reviewer
key equal to the owner key. The chain proves who signed what and in what order. It does not prove
the reviewer is independent: that rests on the designation and the reviewer's own attestation,
which a human must check.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import scipy

from autotrader.research_dev.phase1c4.final import VERSION, design

NAMESPACE = "vibe-trading-1c4"
FINAL = Path(__file__).resolve().parent
ROOT = FINAL.parents[3]
AUTH = FINAL / "authorization"
PROTOCOL = FINAL / "PROTOCOL.md"
RUNTIME = {"python": "3.12.14", "numpy": "2.2.6", "scipy": "1.18.1", "machine": "x86_64"}

# Every file whose bytes determine the confirmation's data, statistics or acceptance.
IMPLEMENTATION_FILES = (
    "autotrader/research_dev/phase1c4/final/__init__.py",
    "autotrader/research_dev/phase1c4/final/design.py",
    "autotrader/research_dev/phase1c4/final/ewc.py",
    "autotrader/research_dev/phase1c4/final/generator.py",
    "autotrader/research_dev/phase1c4/final/kernel.py",
    "autotrader/research_dev/phase1c4/final/worker.py",
    "autotrader/research_dev/phase1c4/final/runner.py",
    "autotrader/research_dev/phase1c4/final/assess.py",
    "autotrader/research_dev/phase1c4/final/authorization.py",
    "autotrader/research_dev/phase1c4/final/PROTOCOL.md",
    "autotrader/research_dev/phase1c4/dgp.py",
    "autotrader/research_dev/phase1c4/evidence.py",
    "autotrader/stats/confirmation_1c3.py",
    "autotrader/stats/studentized.py",
    "autotrader/stats/returns.py",
)
PRE_LOCK = ("allowed_signers", "designation.json", "approval.json", "seed_commitment.json")
POST_LOCK = ("seed_reveal.json", "budget_authorization.json")


class AuthorizationError(RuntimeError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def implementation_digest(root: Path = ROOT) -> str:
    h = hashlib.sha256()
    for rel in IMPLEMENTATION_FILES:
        data = (root / rel).read_bytes().replace(b"\r\n", b"\n")
        h.update(f"{rel}\0{sha256_bytes(data)}\n".encode())
    return h.hexdigest()


def protocol_sha256(root: Path = ROOT) -> str:
    return sha256_bytes((root / "autotrader/research_dev/phase1c4/final/PROTOCOL.md").read_bytes().replace(b"\r\n", b"\n"))


def runtime() -> dict:
    return {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
            "machine": platform.machine()}


def seed_commitment(seed: int, salt_hex: str) -> str:
    if not (isinstance(seed, int) and 0 <= seed < 2**63) or len(bytes.fromhex(salt_hex)) < 16:
        raise AuthorizationError("Seed must be a 63-bit integer and the salt at least 16 bytes of hex")
    return sha256_bytes(f"{seed}:{salt_hex}".encode())


def _time(value: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise AuthorizationError(f"Timestamp without timezone: {value}")
    return t


def _git(*args, root: Path = ROOT) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


# ---------------------------------------------------------------- signatures
def parse_allowed_signers(text: str) -> dict:
    entries = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 4 or parts[1] != f'namespaces="{NAMESPACE}"':
            raise AuthorizationError(f"allowed_signers line must be: <principal> namespaces=\"{NAMESPACE}\" <type> <key>")
        if parts[0] in entries:
            raise AuthorizationError(f"Duplicate principal {parts[0]}")
        entries[parts[0]] = f"{parts[2]} {parts[3]}"
    return entries


def fingerprint(public_key: str) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".pub", delete=False) as fh:
        fh.write(public_key + "\n")
    try:
        out = subprocess.run(["ssh-keygen", "-l", "-E", "sha256", "-f", fh.name], capture_output=True, text=True)
    finally:
        Path(fh.name).unlink()
    if out.returncode:
        raise AuthorizationError("Unreadable public key")
    return out.stdout.split()[1]


def verify_signature(allowed_signers: Path, principal: str, document: Path) -> None:
    sig = document.with_name(document.name + ".sig")
    if not document.is_file() or not sig.is_file():
        raise AuthorizationError(f"Missing {document.name} or its signature")
    with document.open("rb") as fh:
        out = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(allowed_signers), "-I", principal,
                              "-n", NAMESPACE, "-s", str(sig)], stdin=fh, capture_output=True)
    if out.returncode:
        raise AuthorizationError(f"Signature on {document.name} does not verify for {principal}")


def _load(path: Path, schema: str) -> dict:
    try:
        record = json.loads(path.read_text())
    except Exception as exc:  # noqa: BLE001 - fail closed
        raise AuthorizationError(f"Unreadable {path.name}: {exc}") from exc
    if record.get("schema") != schema:
        raise AuthorizationError(f"{path.name}: expected schema {schema}")
    return record


# ---------------------------------------------------------------- pre-lock chain
def verify_pre_lock(auth: Path = AUTH, root: Path = ROOT) -> dict:
    signers = auth / "allowed_signers"
    if not signers.is_file():
        raise AuthorizationError("authorization/allowed_signers missing")
    keys = parse_allowed_signers(signers.read_text())
    des = _load(auth / "designation.json", "1c4-designation/1")
    owner, reviewer = des.get("owner_principal"), des.get("reviewer_principal")
    if set(keys) != {owner, reviewer} or owner == reviewer:
        raise AuthorizationError("allowed_signers must hold exactly the owner and the reviewer principals")
    if keys[owner] == keys[reviewer]:
        raise AuthorizationError("Reviewer key equals owner key")
    if fingerprint(keys[reviewer]) != des.get("reviewer_key_fingerprint"):
        raise AuthorizationError("Designated reviewer fingerprint does not match allowed_signers")
    excluded = {p.lower() for p in des.get("excluded_from_review", [])}
    if not excluded or reviewer.lower() in excluded or des.get("reviewer_name", "").lower() in excluded:
        raise AuthorizationError("Designation must list development/execution parties, and the reviewer may not be one")
    verify_signature(signers, owner, auth / "designation.json")

    app = _load(auth / "approval.json", "1c4-approval/1")
    verify_signature(signers, reviewer, auth / "approval.json")
    if app.get("decision") != "approve":
        raise AuthorizationError("Reviewer decision is not 'approve'")
    if app.get("reviewer_principal") != reviewer or not app.get("independence_attestation"):
        raise AuthorizationError("Approval lacks the reviewer principal or independence attestation")
    if app.get("protocol_sha256") != protocol_sha256(root):
        raise AuthorizationError("Approved protocol differs from PROTOCOL.md")
    if app.get("implementation_digest") != implementation_digest(root):
        raise AuthorizationError("Approved implementation digest differs from the checked-out implementation")
    if app.get("matrix_digest") != design.matrix_digest():
        raise AuthorizationError("Approved matrix differs from design.py")

    com = _load(auth / "seed_commitment.json", "1c4-seed-commitment/1")
    verify_signature(signers, reviewer, auth / "seed_commitment.json")
    if len(com.get("commitment_sha256", "")) != 64:
        raise AuthorizationError("Seed commitment malformed")
    _time(com["published_at"])
    return {"owner": owner, "reviewer": reviewer, "keys": keys, "designation": des, "approval": app,
            "commitment": com}


def write_lock(auth: Path = AUTH, root: Path = ROOT) -> dict:
    facts = verify_pre_lock(auth, root)
    if _git("status", "--porcelain", "--untracked-files=no", root=root):
        raise AuthorizationError("Commit all approved files before creating the lock")
    try:
        _git("merge-base", "--is-ancestor", facts["approval"]["implementation_commit"], "HEAD", root=root)
    except subprocess.CalledProcessError as exc:
        raise AuthorizationError("Approved implementation commit is not an ancestor of HEAD") from exc
    lock = {"schema": "1c4-lock/1", "version": VERSION, "implementation_commit": facts["approval"]["implementation_commit"],
            "head_at_lock": _git("rev-parse", "HEAD", root=root), "protocol_sha256": protocol_sha256(root),
            "implementation_digest": implementation_digest(root), "matrix_digest": design.matrix_digest(),
            "total_trials": design.total_trials(), "runtime": RUNTIME,
            "commitment_sha256": facts["commitment"]["commitment_sha256"],
            "records": {name: sha256_bytes((auth / name).read_bytes())
                        for name in PRE_LOCK + tuple(f"{p}.sig" for p in PRE_LOCK[1:])}}
    (auth / "lock.json").write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    return lock


# ---------------------------------------------------------------- full chain (before running)
def verify_all(auth: Path = AUTH, root: Path = ROOT, check_runtime: bool = True) -> dict:
    """Verify the complete chain; return {'seed', 'budget', 'lock_commit', ...} or raise."""
    facts = verify_pre_lock(auth, root)
    lock = _load(auth / "lock.json", "1c4-lock/1")
    for name, digest in lock["records"].items():
        if sha256_bytes((auth / name).read_bytes()) != digest:
            raise AuthorizationError(f"{name} changed after the lock")
    if (lock["protocol_sha256"], lock["implementation_digest"], lock["matrix_digest"]) != (
            protocol_sha256(root), implementation_digest(root), design.matrix_digest()):
        raise AuthorizationError("Protocol, implementation or matrix differs from the lock")
    if lock["total_trials"] != design.total_trials():
        raise AuthorizationError("Trial count differs from the lock")
    if check_runtime and runtime() != lock["runtime"]:
        raise AuthorizationError(f"Runtime {runtime()} differs from lock {lock['runtime']}")

    rev = _load(auth / "seed_reveal.json", "1c4-seed-reveal/1")
    verify_signature(auth / "allowed_signers", facts["reviewer"], auth / "seed_reveal.json")
    bud = _load(auth / "budget_authorization.json", "1c4-budget/1")
    verify_signature(auth / "allowed_signers", facts["owner"], auth / "budget_authorization.json")
    lock_commit = rev.get("lock_commit")
    if not lock_commit or bud.get("lock_commit") != lock_commit:
        raise AuthorizationError("Reveal and budget must name the same lock commit")
    lock_rel = str((auth / "lock.json").relative_to(root)).replace("\\", "/")
    try:
        committed = _git("show", f"{lock_commit}:{lock_rel}", root=root)
        _git("merge-base", "--is-ancestor", lock_commit, "HEAD", root=root)
        lock_time = _time(_git("show", "-s", "--format=%cI", lock_commit, root=root))
    except subprocess.CalledProcessError as exc:
        raise AuthorizationError("Lock commit missing, not an ancestor of HEAD, or without lock.json") from exc
    if json.loads(committed) != lock:
        raise AuthorizationError("lock.json differs from the lock commit")
    # Concurrent work elsewhere on the branch is allowed; the locked files are not.
    auth_rel = str(auth.relative_to(root)).replace("\\", "/")
    guarded = list(IMPLEMENTATION_FILES) + [f"{auth_rel}/{name}" for name in (*lock["records"], "lock.json")]
    changed = _git("diff", "--name-only", lock_commit, "HEAD", "--", *guarded, root=root).split()
    if changed:
        raise AuthorizationError(f"Locked files changed after the lock: {sorted(changed)}")
    if _git("status", "--porcelain", "--untracked-files=no", root=root):
        raise AuthorizationError("Working tree has uncommitted changes to tracked files")

    seed, salt = rev.get("seed"), rev.get("salt_hex", "")
    if seed_commitment(seed, salt) != lock["commitment_sha256"]:
        raise AuthorizationError("Revealed seed does not match the commitment")
    if not _time(facts["commitment"]["published_at"]) <= lock_time <= _time(rev["revealed_at"]):
        raise AuthorizationError("Seed must be committed before the lock commit and revealed after it")
    limits = {k: bud.get(k) for k in ("cpu_seconds", "ram_mib", "storage_mib", "workers", "usd")}
    if limits["usd"] != 0 or not all(isinstance(limits[k], int) and limits[k] > 0
                                     for k in ("cpu_seconds", "ram_mib", "storage_mib", "workers")):
        raise AuthorizationError("Budget must give positive integer CPU/RAM/storage/worker caps and usd = 0")
    if dt.datetime.now(dt.timezone.utc) > _time(bud["valid_until"]):
        raise AuthorizationError("Budget authorization expired")
    return {"seed": seed, "budget": limits, "lock_commit": lock_commit, "lock": lock,
            "reviewer": facts["reviewer"], "owner": facts["owner"],
            "seed_provenance": {"commitment_sha256": lock["commitment_sha256"],
                                "commitment_published_at": facts["commitment"]["published_at"],
                                "lock_commit": lock_commit, "lock_committed_at": lock_time.isoformat(),
                                "revealed_at": rev["revealed_at"], "supplier": facts["reviewer"],
                                "revealed_salt_hex": salt}}


# ---------------------------------------------------------------- CLI
def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("digests", help="print protocol, implementation and matrix digests for the approval")
    c = sub.add_parser("commit-seed", help="reviewer: print the commitment for a seed and salt")
    c.add_argument("--seed", type=int, required=True)
    c.add_argument("--salt-hex", required=True)
    sub.add_parser("verify-pre-lock")
    sub.add_parser("lock", help="executor: write authorization/lock.json after the pre-lock chain verifies")
    sub.add_parser("verify", help="verify the complete chain (what the runner does first)")
    a = p.parse_args(argv)
    if a.cmd == "digests":
        print(json.dumps({"protocol_sha256": protocol_sha256(), "implementation_digest": implementation_digest(),
                          "matrix_digest": design.matrix_digest(), "total_trials": design.total_trials(),
                          "head": _git("rev-parse", "HEAD")}, indent=2))
    elif a.cmd == "commit-seed":
        print(seed_commitment(a.seed, a.salt_hex))
    elif a.cmd == "verify-pre-lock":
        f = verify_pre_lock()
        print(f"pre-lock chain verified: owner {f['owner']}, reviewer {f['reviewer']}")
    elif a.cmd == "lock":
        print(json.dumps(write_lock(), indent=2))
    elif a.cmd == "verify":
        f = verify_all()
        print(json.dumps({k: f[k] for k in ("lock_commit", "budget", "reviewer", "owner")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
