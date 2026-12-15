"""Standalone tool for the holdout CUSTODIAN, run only on the custodian's own machine.

Needs Python >= 3.11 and the ``cryptography`` package; it imports nothing from this repository, so the
custodian can audit it in full (about 100 lines). Nobody else runs it with the custodian's key.

  keygen  --dir D                 create D/custodian_ed25519.pem (private, passphrase-encrypted, mode 600)
                                  and D/custodian_ed25519.pub.raw (32 bytes) + .pub.hex (to register)
  digest  --file F                SHA-256 of a sealed holdout payload file
  sign    --key K --kind KIND --fields JSON --expires ISO --out OUT
                                  sign one custody record; KIND in validation_protocol, candidate_approval,
                                  validation_release, holdout_seal, paper_blackouts
The envelope is {"payload": {...fields, kind, version, expires_at}, "signature": hex(Ed25519(canonical(payload)))},
exactly what autotrader.validation_custody.signed_record verifies.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

VERSIONS = {"validation_protocol": 3, "validation_release": 2, "candidate_approval": 2, "holdout_seal": 1,
            "paper_blackouts": 1}


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _write_private(path: Path, data: bytes) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
        fh.write(data)


def keygen(d: Path, passphrase: bytes) -> bytes:
    if len(passphrase) < 12:
        sys.exit("Passphrase must be at least 12 characters")
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = Ed25519PrivateKey.generate()
    _write_private(d / "custodian_ed25519.pem", key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(passphrase)))
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    (d / "custodian_ed25519.pub.raw").write_bytes(raw)
    (d / "custodian_ed25519.pub.hex").write_text(raw.hex() + "\n")
    return raw


def sign(key_path: Path, passphrase: bytes, kind: str, fields: dict, expires: str) -> dict:
    if kind not in VERSIONS:
        sys.exit(f"Unknown kind {kind}")
    if {"kind", "version", "expires_at"} & set(fields):
        sys.exit("fields must not contain kind, version or expires_at")
    key = serialization.load_pem_private_key(key_path.read_bytes(), passphrase)
    payload = {**fields, "kind": kind, "version": VERSIONS[kind], "expires_at": expires}
    return {"payload": payload, "signature": key.sign(canonical(payload).encode()).hex()}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen").add_argument("--dir", type=Path, required=True)
    sub.add_parser("digest").add_argument("--file", type=Path, required=True)
    s = sub.add_parser("sign")
    s.add_argument("--key", type=Path, required=True)
    s.add_argument("--kind", required=True)
    s.add_argument("--fields", type=Path, required=True, help="JSON file with the record's fields")
    s.add_argument("--expires", required=True, help="e.g. 2027-01-31T00:00:00Z")
    s.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    if a.cmd == "keygen":
        pw = getpass.getpass("New key passphrase: ").encode()
        if pw != getpass.getpass("Repeat passphrase: ").encode():
            sys.exit("Passphrases differ")
        raw = keygen(a.dir, pw)
        print(f"public key (register this): {raw.hex()}")
        print(f"public key fingerprint sha256: {hashlib.sha256(raw).hexdigest()}")
    elif a.cmd == "digest":
        print(hashlib.sha256(a.file.read_bytes()).hexdigest())
    else:
        env = sign(a.key, getpass.getpass("Key passphrase: ").encode(), a.kind,
                   json.loads(a.fields.read_text()), a.expires)
        a.out.write_text(json.dumps(env, indent=2, sort_keys=True) + "\n")
        print(f"signed {a.kind} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
