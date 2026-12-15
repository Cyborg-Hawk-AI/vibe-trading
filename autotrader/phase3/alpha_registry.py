"""Append-only, hash-chained alpha registry (mandate statuses). Entries may carry metrics; a registry holding
founder-only metrics stays local. `public_view` strips everything but identity, status and gate outcome.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

STATUSES = ("UNTESTED", "DEVELOPMENT_DIAGNOSTIC_ONLY", "EXPLORATORY_REJECTED", "EXPLORATORY_PROMISING",
            "CONFIRMATION_PENDING", "HOLDOUT_PENDING", "INDEPENDENTLY_VALIDATED")
# INDEPENDENTLY_VALIDATED needs the signed confirmation and the custodian holdout; this tool never infers it.
FORBIDDEN_WITHOUT_EVIDENCE = {"CONFIRMATION_PENDING": "confirmation_authorization_sha256",
                              "HOLDOUT_PENDING": "confirmation_result_sha256",
                              "INDEPENDENTLY_VALIDATED": "custodian_holdout_receipt_sha256"}
FIELDS = ("candidate_id", "family", "status", "mechanism", "economic_rationale", "signal", "data", "holding_period",
          "execution", "parameter_space", "failure_modes", "rejection_criteria", "trials_counted", "registration_sha256",
          "snapshot_sha256", "result_sha256", "gate_decision", "reasons", "metrics")
PUBLIC = ("candidate_id", "family", "status", "mechanism", "trials_counted", "registration_sha256", "snapshot_sha256",
          "result_sha256", "gate_decision", "reasons_public")


def _h(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out, prev = [], "0" * 64
    for line in path.read_text().splitlines():
        e = json.loads(line)
        body = {k: v for k, v in e.items() if k != "entry_sha256"}
        if e["prev_sha256"] != prev or _h(body) != e["entry_sha256"]:
            raise ValueError(f"registry chain broken at seq {e.get('seq')}")
        prev = e["entry_sha256"]
        out.append(e)
    return out


def append(path: Path, entry: dict) -> dict:
    if entry.get("status") not in STATUSES:
        raise ValueError(f"unknown status {entry.get('status')!r}")
    need = FORBIDDEN_WITHOUT_EVIDENCE.get(entry["status"])
    if need and not entry.get(need):
        raise ValueError(f"{entry['status']} requires {need}")
    chain = read(path)
    body = {**{k: entry.get(k) for k in FIELDS}, **{k: entry[k] for k in FORBIDDEN_WITHOUT_EVIDENCE.values() if k in entry},
            "seq": len(chain), "recorded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "prev_sha256": chain[-1]["entry_sha256"] if chain else "0" * 64}
    body["entry_sha256"] = _h(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(body, sort_keys=True) + "\n")
    return body


def current(path: Path) -> dict[str, dict]:
    latest = {}
    for e in read(path):
        latest[e["candidate_id"]] = e
    return latest


def public_view(path: Path) -> list[dict]:
    rows = []
    for e in current(path).values():
        r = {k: e.get(k) for k in PUBLIC if k != "reasons_public"}
        r["reasons_public"] = [x.split(":")[0] for x in (e.get("reasons") or [])]   # criterion ids only, no values
        rows.append(r)
    return rows
