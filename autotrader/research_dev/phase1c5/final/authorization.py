"""Authorization chain for the Phase 1C.5 confirmation: the 1C.4 chain, in namespace ``vibe-trading-1c5``.

Order: designation (owner) -> approval + seed_commitment (reviewer) -> lock.json committed (lock commit L) ->
seed_reveal naming L (reviewer) + budget naming L (owner). The same owner and reviewer keys as Phase 1C.4 may be
used; allowed_signers lists them under this namespace. Fail-closed at every step."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from autotrader.research_dev.phase1c4.final.authorization import (  # generic helpers only
    AuthorizationError, _git, _time, fingerprint, runtime, seed_commitment, sha256_bytes)
from autotrader.research_dev.phase1c5.final import VERSION, design

NAMESPACE = "vibe-trading-1c5"
FINAL = Path(__file__).resolve().parent
ROOT = FINAL.parents[3]
AUTH = FINAL / "authorization"
RUNTIME = {"python": "3.12.14", "numpy": "2.2.6", "scipy": "1.18.1", "machine": "x86_64"}
IMPLEMENTATION_FILES = tuple(f"autotrader/research_dev/{p}" for p in (
    "phase1c5/final/__init__.py", "phase1c5/final/design.py", "phase1c5/final/worker.py", "phase1c5/final/runner.py",
    "phase1c5/final/evidence.py", "phase1c5/final/sign.py", "phase1c5/final/assess.py", "phase1c5/final/authorization.py", "phase1c5/final/PROTOCOL.md",
    "phase1c5/prereg.py", "phase1c5/common.py", "phase1c5/alpha.py", "phase1c5/multiplicity.py",
    "phase1c5/selection.py", "phase1c4/final/generator.py", "phase1c4/final/kernel.py", "phase1c4/final/ewc.py",
    "phase1c4/final/worker.py", "phase1c4/final/runner.py", "phase1c4/final/authorization.py",
    "phase1c4/dgp.py", "phase1c4/evidence.py"))
PRE_LOCK = ("allowed_signers", "designation.json", "approval.json", "seed_commitment.json")


def implementation_digest(root: Path = ROOT) -> str:
    h = hashlib.sha256()
    for rel in IMPLEMENTATION_FILES:
        data = (root / rel).read_bytes().replace(b"\r\n", b"\n")
        h.update(f"{rel}\0{sha256_bytes(data)}\n".encode())
    return h.hexdigest()


def output_digest(path: Path) -> str:
    return sha256_bytes(str(path.expanduser().resolve()).encode())


def protocol_sha256(root: Path = ROOT) -> str:
    return sha256_bytes((root / "autotrader/research_dev/phase1c5/final/PROTOCOL.md").read_bytes().replace(b"\r\n", b"\n"))


def parse_allowed_signers(text: str) -> dict:
    entries = {}
    for line in filter(None, (ln.strip() for ln in text.splitlines())):
        if line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 4 or parts[1] != f'namespaces="{NAMESPACE}"' or parts[0] in entries:
            raise AuthorizationError(f"allowed_signers: one '<principal> namespaces=\"{NAMESPACE}\" <type> <key>' each")
        entries[parts[0]] = f"{parts[2]} {parts[3]}"
    return entries


def verify_signature(signers: Path, principal: str, document: Path) -> None:
    sig = document.with_name(document.name + ".sig")
    if not document.is_file() or not sig.is_file():
        raise AuthorizationError(f"Missing {document.name} or its signature")
    with document.open("rb") as fh:
        out = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(signers), "-I", principal, "-n", NAMESPACE,
                              "-s", str(sig)], stdin=fh, capture_output=True)
    if out.returncode:
        raise AuthorizationError(f"Signature on {document.name} does not verify for {principal}")


def _load(path: Path, schema: str) -> dict:
    try:
        rec = json.loads(path.read_text())
    except Exception as exc:  # noqa: BLE001 - fail closed
        raise AuthorizationError(f"Unreadable {path.name}: {exc}") from exc
    if rec.get("schema") != schema:
        raise AuthorizationError(f"{path.name}: expected schema {schema}")
    return rec


def verify_pre_lock(auth: Path = AUTH, root: Path = ROOT) -> dict:
    signers = auth / "allowed_signers"
    if not signers.is_file():
        raise AuthorizationError("authorization/allowed_signers missing")
    keys = parse_allowed_signers(signers.read_text())
    des = _load(auth / "designation.json", "1c5-designation/1")
    owner, reviewer = des.get("owner_principal"), des.get("reviewer_principal")
    if set(keys) != {owner, reviewer} or owner == reviewer or keys[owner] == keys[reviewer]:
        raise AuthorizationError("allowed_signers must hold exactly two distinct principals and keys")
    if fingerprint(keys[reviewer]) != des.get("reviewer_key_fingerprint"):
        raise AuthorizationError("Designated reviewer fingerprint does not match allowed_signers")
    excluded = {p.lower() for p in des.get("excluded_from_review", [])}
    if not excluded or reviewer.lower() in excluded or des.get("reviewer_name", "").lower() in excluded:
        raise AuthorizationError("Designation must exclude development parties, and the reviewer may not be one")
    verify_signature(signers, owner, auth / "designation.json")
    app = _load(auth / "approval.json", "1c5-approval/1")
    verify_signature(signers, reviewer, auth / "approval.json")
    if app.get("decision") != "approve" or app.get("reviewer_principal") != reviewer \
            or not app.get("independence_attestation"):
        raise AuthorizationError("Approval missing, not 'approve', or without the reviewer's attestation")
    if (app.get("protocol_sha256"), app.get("implementation_digest"), app.get("matrix_digest")) != (
            protocol_sha256(root), implementation_digest(root), design.matrix_digest()):
        raise AuthorizationError("Approved protocol, implementation or matrix differs from the checkout")
    com = _load(auth / "seed_commitment.json", "1c5-seed-commitment/1")
    verify_signature(signers, reviewer, auth / "seed_commitment.json")
    if len(com.get("commitment_sha256", "")) != 64:
        raise AuthorizationError("Seed commitment malformed")
    _time(com["published_at"])
    return {"owner": owner, "reviewer": reviewer, "approval": app, "commitment": com}


def write_lock(auth: Path = AUTH, root: Path = ROOT) -> dict:
    facts = verify_pre_lock(auth, root)
    if _git("status", "--porcelain", "--untracked-files=no", root=root):
        raise AuthorizationError("Commit all approved files before creating the lock")
    try:
        _git("merge-base", "--is-ancestor", facts["approval"]["implementation_commit"], "HEAD", root=root)
    except subprocess.CalledProcessError as exc:
        raise AuthorizationError("Approved implementation commit is not an ancestor of HEAD") from exc
    lock = {"schema": "1c5-lock/1", "version": VERSION, "implementation_commit": facts["approval"]["implementation_commit"],
            "head_at_lock": _git("rev-parse", "HEAD", root=root), "protocol_sha256": protocol_sha256(root),
            "implementation_digest": implementation_digest(root), "matrix_digest": design.matrix_digest(),
            "total_replications": design.total_replications(), "runtime": RUNTIME,
            "commitment_sha256": facts["commitment"]["commitment_sha256"],
            "records": {n: sha256_bytes((auth / n).read_bytes()) for n in PRE_LOCK + tuple(f"{p}.sig" for p in PRE_LOCK[1:])}}
    (auth / "lock.json").write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    return lock


def verify_all(auth: Path = AUTH, root: Path = ROOT, check_runtime: bool = True) -> dict:
    facts = verify_pre_lock(auth, root)
    lock = _load(auth / "lock.json", "1c5-lock/1")
    for name, digest in lock["records"].items():
        if sha256_bytes((auth / name).read_bytes()) != digest:
            raise AuthorizationError(f"{name} changed after the lock")
    if (lock["protocol_sha256"], lock["implementation_digest"], lock["matrix_digest"], lock["total_replications"]) != (
            protocol_sha256(root), implementation_digest(root), design.matrix_digest(), design.total_replications()):
        raise AuthorizationError("Protocol, implementation or matrix differs from the lock")
    if check_runtime and runtime() != lock["runtime"]:
        raise AuthorizationError(f"Runtime {runtime()} differs from lock {lock['runtime']}")
    rev = _load(auth / "seed_reveal.json", "1c5-seed-reveal/1")
    verify_signature(auth / "allowed_signers", facts["reviewer"], auth / "seed_reveal.json")
    bud = _load(auth / "budget_authorization.json", "1c5-budget/2")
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
    auth_rel = str(auth.relative_to(root)).replace("\\", "/")
    guarded = list(IMPLEMENTATION_FILES) + [f"{auth_rel}/{n}" for n in (*lock["records"], "lock.json")]
    if _git("diff", "--name-only", lock_commit, "HEAD", "--", *guarded, root=root).split():
        raise AuthorizationError("Locked files changed after the lock")
    if _git("status", "--porcelain", "--untracked-files=no", root=root):
        raise AuthorizationError("Working tree has uncommitted changes to tracked files")
    seed, salt = rev.get("seed"), rev.get("salt_hex", "")
    if seed_commitment(seed, salt) != lock["commitment_sha256"]:
        raise AuthorizationError("Revealed seed does not match the commitment")
    if not _time(facts["commitment"]["published_at"]) <= lock_time <= _time(rev["revealed_at"]):
        raise AuthorizationError("Seed must be committed before the lock commit and revealed after it")
    output_sha256 = bud.get("output_sha256")
    if (not isinstance(output_sha256, str) or len(output_sha256) != 64
            or any(c not in "0123456789abcdef" for c in output_sha256)):
        raise AuthorizationError("Budget must bind the authorized output directory")
    limits = {k: bud.get(k) for k in ("cpu_seconds", "ram_mib", "storage_mib", "workers", "usd")}
    if type(limits["usd"]) is not int or limits["usd"] != 0 or not all(type(limits[k]) is int and limits[k] > 0
                                     for k in ("cpu_seconds", "ram_mib", "storage_mib", "workers")):
        raise AuthorizationError("Budget must give positive integer CPU/RAM/storage/worker caps and usd = 0")
    if dt.datetime.now(dt.timezone.utc) > _time(bud["valid_until"]):
        raise AuthorizationError("Budget authorization expired")
    signed_inputs = ("allowed_signers", "lock.json", *PRE_LOCK[1:], "seed_reveal.json", "budget_authorization.json")
    package = {name: sha256_bytes((auth / name).read_bytes()) for name in (
        *signed_inputs, *(name + ".sig" for name in signed_inputs if name.endswith(".json") and name != "lock.json"),
    )}
    return {"seed": seed, "budget": limits, "lock_commit": lock_commit, "lock": lock, "reviewer": facts["reviewer"],
            "output_sha256": output_sha256, "authorization_sha256": sha256_bytes(json.dumps(package, sort_keys=True).encode())}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd", choices=["digests", "verify-pre-lock", "lock", "verify"])
    a = p.parse_args(argv)
    if a.cmd == "digests":
        print(json.dumps({"protocol_sha256": protocol_sha256(), "implementation_digest": implementation_digest(),
                          "matrix_digest": design.matrix_digest(), "cells": design.counts(),
                          "total_replications": design.total_replications()}, indent=1))
    elif a.cmd == "verify-pre-lock":
        verify_pre_lock()
        print("pre-lock chain verified")
    elif a.cmd == "lock":
        print(json.dumps(write_lock(), indent=1))
    else:
        f = verify_all()
        print(json.dumps({"lock_commit": f["lock_commit"], "budget": f["budget"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
