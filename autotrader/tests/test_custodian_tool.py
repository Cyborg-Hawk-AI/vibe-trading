"""The standalone custodian tool produces envelopes the custody service accepts (throwaway keys only)."""
from __future__ import annotations

import importlib.util
import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from autotrader.journal import canonical
from autotrader.validation_custody import signed_record

TOOL = Path(__file__).resolve().parents[2] / "tools" / "custodian" / "custodian_tool.py"
spec = importlib.util.spec_from_file_location("custodian_tool", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
PW = b"correct horse battery"


def test_canonical_matches_service():
    v = {"b": [1, 2.5, "é"], "a": {"z": None}}
    assert tool.canonical(v) == canonical(v)


def test_keygen_private_mode_and_seal_verifies(tmp_path):
    raw = tool.keygen(tmp_path / "k", PW)
    pem = tmp_path / "k" / "custodian_ed25519.pem"
    if os.name == "posix":
        assert stat.S_IMODE(pem.stat().st_mode) == 0o600
    assert b"ENCRYPTED" in pem.read_bytes()
    env = tool.sign(pem, PW, "holdout_seal", {"dataset_id": "prospective-2027q1", "dataset_sha256": "ab" * 32,
                                              "start": "2027-01-04", "end": "2027-03-31"}, "2027-06-30T00:00:00Z")
    payload = signed_record(Ed25519PublicKey.from_public_bytes(raw), env, "holdout_seal", datetime.now(UTC))
    assert payload["dataset_id"] == "prospective-2027q1"


def test_wrong_passphrase_and_reserved_fields(tmp_path):
    tool.keygen(tmp_path / "k", PW)
    pem = tmp_path / "k" / "custodian_ed25519.pem"
    with pytest.raises(ValueError):
        tool.sign(pem, b"wrong passphrase!", "holdout_seal", {}, "2027-01-01T00:00:00Z")
    with pytest.raises(SystemExit):
        tool.sign(pem, PW, "holdout_seal", {"kind": "x"}, "2027-01-01T00:00:00Z")
    with pytest.raises(SystemExit):
        tool.keygen(tmp_path / "k2", b"short")
    with pytest.raises(FileExistsError):
        tool.keygen(tmp_path / "k", PW)
