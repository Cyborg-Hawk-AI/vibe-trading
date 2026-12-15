"""Strict Phase 1C.5 evidence binding for runner and independent assessor."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from autotrader.research_dev.phase1c5 import prereg
from autotrader.research_dev.phase1c5.final import VERSION, design

SCHEMA = "1c5-evidence/2"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def read(path):
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("Duplicate evidence keys")
        return result

    if path.is_symlink():
        raise ValueError("Symlinked evidence")
    value = json.loads(path.read_text(), object_pairs_hook=unique)
    digest(value)
    return value


def context(facts):
    return {
        "schema": SCHEMA, "version": VERSION, "mode": "confirmation",
        "lock_commit": facts["lock_commit"], "authorization_sha256": facts["authorization_sha256"],
        "protocol": facts["lock"]["protocol_sha256"], "implementation": facts["lock"]["implementation_digest"],
        "matrix": facts["lock"]["matrix_digest"], "output_sha256": facts["output_sha256"], "runtime": facts["lock"]["runtime"],
        "seed_sha256": digest(facts["seed"]), "budget": facts["budget"],
    }


@contextmanager
def exclusive(out):
    out.mkdir(parents=True, exist_ok=True)
    with (out / ".writer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def relative(cell, block):
    return f"blocks/{cell['index']:03}/{block:03}.json"


def inputs(cell, block, master, provenance):
    return {
        "context": provenance, "cell": cell, "block": block,
        "stream_sha256": digest([master, design.CLAIMS[cell["claim"]][0], cell["index"], block]),
    }


def number(value, lower=None, upper=None):
    return (type(value) in (int, float) and math.isfinite(value)
            and (lower is None or value >= lower) and (upper is None or value <= upper))


def stats_valid(cell, stats):
    n = cell["block_size"]

    def counts(data, keys, limit=n):
        return set(data) == set(keys) and all(type(x) is int and 0 <= x <= limit for x in data.values())

    if type(stats["N"]) is not int or stats["N"] != n or not number(stats["cpu"], 0):
        return False
    claim = cell["claim"]
    base = {"N", "cpu"}
    if claim == "C5-A":
        rows = stats["effects"]
        return (set(stats) == base | {"effects"}
                and set(rows) == set(map(str, prereg.ALPHA["effects_resid_sd"]))
                and all(counts(row, ("reject", "cover1", "cover2", "refused"))
                        and max(row[k] for k in ("reject", "cover1", "cover2")) + row["refused"] <= n
                        for row in rows.values()))
    if claim == "C5-B1":
        rows = stats["estimands"]
        return (set(stats) == base | {"estimands"}
                and set(rows) == set(prereg.TAIL["estimands"])
                and all(set(row) == {"refused", "levels"} and counts({"refused": row["refused"]}, ("refused",))
                        and counts(row["levels"], map(str, prereg.TAIL["levels"]), n - row["refused"])
                        and all(a >= b for a, b in zip(
                            [row["levels"][str(k)] for k in sorted(prereg.TAIL["levels"], reverse=True)],
                            [row["levels"][str(k)] for k in sorted(prereg.TAIL["levels"], reverse=True)][1:]))
                        for row in rows.values()))
    if claim == "C5-B2":
        return (set(stats) == base | {"fdr"} and set(stats["fdr"]) == {"BH_D2", "BY_D2"}
                and all(number(x, 0, 1) for x in stats["fdr"].values()))
    return (set(stats) == base | {"reject", "bias"} and counts({"reject": stats["reject"]}, ("reject",))
            and number(stats["bias"]))


def validate(out, ledger, cells, master, provenance, *, complete=False):
    if (set(ledger) != {"context", "status", "sessions", "blocks"} or ledger["context"] != provenance
            or ledger["status"] not in {"running", "interrupted", "complete"}):
        raise ValueError("Wrong evidence context or status")
    expected = {relative(c, b): (c, b) for c in cells for b in range(c["blocks"])}
    entries = ledger["blocks"]
    if (out / "blocks").is_symlink():
        raise ValueError("Symlinked block directory")
    paths = list((out / "blocks").rglob("*"))
    actual = {p.relative_to(out).as_posix() for p in paths if not p.is_dir()}
    if any(p.is_symlink() for p in paths) or actual != set(entries) or not actual <= expected.keys():
        raise ValueError("Missing, orphaned or unexpected block evidence")
    if complete and ledger["status"] != "complete":
        raise ValueError("Confirmation has no complete checkpoint")
    if ledger["status"] == "complete" and actual != set(expected):
        raise ValueError("Incomplete confirmation")
    cpu = 0
    recorded = 0
    if not ledger["sessions"]:
        raise ValueError("Missing execution ledger")
    for session in ledger["sessions"]:
        if (not number(session["cpu_seconds"], 0) or not number(session["peak_pss_mib"], 0, provenance["budget"]["ram_mib"])
                or type(session["blocks"]) is not int or session["blocks"] < 0):
            raise ValueError("Invalid resource ledger")
        cpu += session["cpu_seconds"]
        recorded += session["blocks"]
    if cpu > provenance["budget"]["cpu_seconds"] or recorded != len(entries):
        raise ValueError("Checkpoint contradicts budget or accepted block count")
    used_storage = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    if used_storage > provenance["budget"]["storage_mib"] * 2**20:
        raise ValueError("Checkpoint exceeds signed storage budget")
    output = {}
    for path, expected_hash in entries.items():
        c, b = expected[path]
        rec = read(out / path)
        if (set(rec) != {"inputs", "stats"} or digest(rec) != expected_hash
                or rec["inputs"] != inputs(c, b, master, provenance) or not stats_valid(c, rec["stats"])):
            raise ValueError(f"Invalid or substituted block: {path}")
        output.setdefault(c["index"], {})[b] = rec["stats"]
    return output


def authenticated_ledger(out, facts, expected_sha256):
    from autotrader.research_dev.phase1c5.final import authorization

    path = out / "ledger.json"
    sig = path.with_name(path.name + ".sig")
    if path.is_symlink() or sig.is_symlink() or not sig.is_file():
        raise authorization.AuthorizationError("Missing or unsafe ledger signature")
    with TemporaryDirectory(prefix="1c5-evidence-") as tmp:
        snapshot = Path(tmp) / path.name
        raw = path.read_bytes()
        if not expected_sha256 or hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise authorization.AuthorizationError("Checkpoint differs from the independently retained digest")
        snapshot.write_bytes(raw)
        snapshot.with_name(sig.name).write_bytes(sig.read_bytes())
        authorization.verify_signature(authorization.AUTH / "allowed_signers", facts["reviewer"], snapshot)
        return read(snapshot)
