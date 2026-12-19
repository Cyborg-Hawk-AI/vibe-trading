"""Versioned evidence and orchestration safeguards for future 1C.4 confirmation (development).

Independent of the frozen 1C.3 code paths on purpose: counts are rebuilt from raw bytes with
``numpy.unpackbits``, Clopper–Pearson limits are found by bisection on the regularized incomplete
beta function (not ``scipy.stats.beta.ppf``), and the Gaussian oracle long-run variance is built
from MA(infinity) impulse responses (not the frozen state-space recursion).

Everything fails closed: unreadable budgets, ledgers, manifests or provenance raise.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path

import numpy as np
from scipy import signal, special
from scipy.stats import norm


class EvidenceError(RuntimeError):
    """Evidence or orchestration precondition failed; the caller must stop."""


# ---------------------------------------------------------------- durable atomic files
def atomic_write_bytes(path: Path, data: bytes) -> str:
    """Write via a same-directory temp file, fsync file and directory, then atomic replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(temp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    if hasattr(os, "O_DIRECTORY"):
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return hashlib.sha256(data).hexdigest()


def atomic_write_json(path: Path, obj) -> str:
    return atomic_write_bytes(path, json.dumps(obj, sort_keys=True, allow_nan=False, indent=1).encode())


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def build_manifest(root: Path, files) -> dict:
    root = Path(root)
    entries = {str(Path(f).relative_to(root)).replace(os.sep, "/"): {"sha256": sha256_file(f), "bytes": Path(f).stat().st_size}
               for f in sorted(files)}
    body = json.dumps(entries, sort_keys=True).encode()
    return {"files": entries, "count": len(entries), "manifest_sha256": hashlib.sha256(body).hexdigest()}


def verify_manifest(root: Path, manifest: dict) -> None:
    body = json.dumps(manifest["files"], sort_keys=True).encode()
    if hashlib.sha256(body).hexdigest() != manifest["manifest_sha256"] or len(manifest["files"]) != manifest["count"]:
        raise EvidenceError("Manifest digest or count mismatch")
    for name, entry in manifest["files"].items():
        path = Path(root) / name
        if not path.is_file() or sha256_file(path) != entry["sha256"]:
            raise EvidenceError(f"Evidence file missing or altered: {name}")


# ---------------------------------------------------------------- budgets and limits
class CpuLedger:
    """Persistent CPU-second ledger; a job starts only if it fits under the stop threshold."""

    def __init__(self, path: Path, budget: float, stop: float):
        if not 0 < stop <= budget:
            raise EvidenceError("Invalid budget configuration")
        self.path, self.budget, self.stop = Path(path), float(budget), float(stop)
        if self.path.exists():
            try:
                state = json.loads(self.path.read_text())
                self.used = float(state["cpu_seconds_used"])
                self.jobs = list(state["jobs"])
            except Exception as exc:  # noqa: BLE001 - fail closed on any unreadable ledger
                raise EvidenceError(f"CPU ledger unreadable: {exc}") from exc
            if not math.isfinite(self.used) or self.used < 0:
                raise EvidenceError("CPU ledger corrupt")
        else:
            self.used, self.jobs = 0.0, []

    def admit(self, projected: float) -> None:
        if not (math.isfinite(projected) and projected >= 0):
            raise EvidenceError("Projected cost unknown: refusing to start")
        if self.used + projected > self.stop:
            raise EvidenceError(f"CPU budget stop: used {self.used:.0f}s + projected {projected:.0f}s > {self.stop:.0f}s")

    def record(self, name: str, seconds: float) -> None:
        self.used += float(seconds)
        self.jobs.append({"job": name, "cpu_seconds": round(float(seconds), 3), "at": time.time()})
        atomic_write_json(self.path, {"budget": self.budget, "stop": self.stop, "cpu_seconds_used": self.used,
                                      "jobs": self.jobs})


def require_spend_headroom(read_spend_fraction, limit_fraction: float = 0.8) -> float:
    """Fail-closed cloud spend guard: any read failure, missing or non-finite value aborts.

    ``read_spend_fraction`` returns actual spend / authorized cap. Unlike the 1C.3 orchestrator's
    ``_budget_spend_pct`` (fail-open: logs and proceeds on exceptions), this never proceeds blind.
    """
    try:
        value = read_spend_fraction()
    except Exception as exc:  # noqa: BLE001
        raise EvidenceError(f"Budget unreadable, aborting: {exc}") from exc
    if value is None or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise EvidenceError("Budget value unavailable or invalid, aborting")
    if value >= limit_fraction:
        raise EvidenceError(f"Spend {value:.1%} of cap reaches the {limit_fraction:.0%} stop")
    return float(value)


def apply_worker_limits(cpu_seconds: int, address_bytes: int) -> None:
    """Hard per-worker CPU and memory limits (POSIX). Exceeding them kills the worker."""
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_AS, (address_bytes, address_bytes))


# ---------------------------------------------------------------- matrices and raw flags
def validate_matrix(observed: list[dict], expected: list[dict]) -> None:
    """Exact cell equality, no duplicates, no missing or extra cells."""
    keys = [json.dumps(c, sort_keys=True) for c in observed]
    if len(set(keys)) != len(keys):
        raise EvidenceError("Duplicated cells")
    want = [json.dumps(c, sort_keys=True) for c in expected]
    if set(keys) != set(want) or len(keys) != len(want):
        raise EvidenceError(f"Matrix mismatch: missing {len(set(want) - set(keys))}, extra {len(set(keys) - set(want))}")


def validate_flags(flags: bytes, replications: int) -> np.ndarray:
    """1C.3 flag bytes: bits 0..2 (reject, cover2, cover1) or exactly 8 (refused alone)."""
    arr = np.frombuffer(flags, dtype=np.uint8)
    if arr.size != replications:
        raise EvidenceError(f"Expected {replications} trial flags, found {arr.size}")
    if np.any((arr > 7) & (arr != 8)):
        raise EvidenceError("Invalid trial flag (refusal combined with outcomes or unknown bit)")
    return arr


def reconstruct_counts(arr: np.ndarray, rejection_name: str) -> dict:
    bits = np.unpackbits(arr[:, None], axis=1, bitorder="little")[:, :4].sum(axis=0)
    return {rejection_name: int(bits[0]), "coverage_two": int(bits[1]), "coverage_one": int(bits[2]),
            "refused": int(bits[3])}


# ---------------------------------------------------------------- independent assessment
def _bisect(f, lo=0.0, hi=1.0, iters=200):
    for _ in range(iters):
        mid = (lo + hi) / 2
        if f(mid):
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def cp_lower(k: int, n: int, tail: float) -> float:
    """Largest p with P(X >= k | p) <= tail, i.e. I_p(k, n-k+1) = tail (bisection)."""
    if k == 0:
        return 0.0
    return _bisect(lambda p: special.betainc(k, n - k + 1, p) >= tail)


def cp_upper(k: int, n: int, tail: float) -> float:
    """Smallest p with P(X <= k | p) <= tail, i.e. 1 - I_p(k+1, n-k) = tail (bisection)."""
    if k >= n:
        return 1.0
    return _bisect(lambda p: 1.0 - special.betainc(k + 1, n - k, p) <= tail)


def arma_lrv_n(phi, theta, n: int, terms: int = 4000) -> float:
    """V_n for a unit-variance Gaussian ARMA via MA(inf) weights (independent of the frozen code)."""
    impulse = np.zeros(terms)
    impulse[0] = 1.0
    psi = signal.lfilter(np.r_[1.0, theta], np.r_[1.0, -np.asarray(phi, float)], impulse)
    full = np.correlate(psi, psi, mode="full")[terms - 1:]
    gamma = full[:n] / full[0]
    k = np.arange(1, n)
    return float(gamma[0] + 2 * np.sum((1 - k / n) * gamma[1:]))


def independent_assess(spec: dict, counts: dict, total_cells: int, linear: dict) -> dict:
    """Re-implementation of the 1C.3 acceptance rules from the protocol text, not the code."""
    n = spec["replications"]
    tail = 0.05 / (total_cells * 8)
    refused = counts["refused"]
    name = "size" if spec["effect"] == 0 else "power"
    required = {"coverage_two": (.935, .965), "coverage_one": (.935, .965), "refused": (0.0, .005)}
    if name == "size":
        required["size"] = (.04, .06)
    elif spec["estimand"] == "mean" and spec["case"] in linear and spec["effect"] in (.10, .15):
        phi, theta = linear[spec["case"]]
        v = arma_lrv_n(phi, theta, spec["n"])
        oracle = float(norm.sf(norm.isf(.05) - spec["effect"] * math.sqrt(spec["n"] / v)))
        required["power"] = (oracle - .05, 1.0)
    out = {}
    for key, k in counts.items():
        lo = cp_lower(k, n, tail)
        hi = cp_upper(k + (refused if key != "refused" else 0), n, tail)
        req = required.get(key)
        out[key] = {"count": k, "observed": k / n, "interval": [lo, hi], "required": req,
                    "pass": None if req is None else bool(req[0] <= lo and hi <= req[1])}
    return out


# ---------------------------------------------------------------- seeds and termination
def seed_commitment(seed: int, salt_hex: str) -> str:
    """SHA-256 commitment published by the independent seed supplier before the Git lock."""
    if not (isinstance(seed, int) and 0 <= seed < 2 ** 63) or len(bytes.fromhex(salt_hex)) < 16:
        raise EvidenceError("Seed must be a 63-bit integer and the salt at least 16 bytes")
    return hashlib.sha256(f"{seed}:{salt_hex}".encode()).hexdigest()


SEED_PROVENANCE_FIELDS = ("supplier", "supplier_independence_statement", "commitment_sha256",
                          "commitment_published_at", "commitment_location", "lock_commit",
                          "lock_committed_at", "revealed_seed", "revealed_salt_hex", "revealed_at")


def verify_seed_provenance(record: dict) -> None:
    missing = [f for f in SEED_PROVENANCE_FIELDS if not record.get(f) and record.get(f) != 0]
    if missing:
        raise EvidenceError(f"Seed provenance incomplete: {missing}")
    if seed_commitment(record["revealed_seed"], record["revealed_salt_hex"]) != record["commitment_sha256"]:
        raise EvidenceError("Revealed seed does not match its commitment")
    if not record["commitment_published_at"] < record["lock_committed_at"] <= record["revealed_at"]:
        raise EvidenceError("Seed must be committed before the lock and revealed after it")


TERMINATION_FIELDS = ("instances_launched", "instances_terminated_verified", "describe_instances_empty_at",
                      "spot_requests_cancelled", "cost_explorer_total_usd", "authorized_cap_usd",
                      "verifier", "verifier_independent_of_operator")


def verify_termination_report(report: dict) -> None:
    missing = [f for f in TERMINATION_FIELDS if f not in report]
    if missing:
        raise EvidenceError(f"Termination report incomplete: {missing}")
    if set(report["instances_launched"]) != set(report["instances_terminated_verified"]):
        raise EvidenceError("Not every launched instance has verified termination")
    if not report["spot_requests_cancelled"] or not report["verifier_independent_of_operator"]:
        raise EvidenceError("Spot cancellation or independent verification missing")
    if not 0 <= float(report["cost_explorer_total_usd"]) <= float(report["authorized_cap_usd"]):
        raise EvidenceError("Spend exceeds the authorized cap or is invalid")
