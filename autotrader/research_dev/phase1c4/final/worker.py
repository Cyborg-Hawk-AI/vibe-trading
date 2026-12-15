"""Worker-side cell execution and checkpoint format (imports only numpy and the stdlib)."""

from __future__ import annotations

import base64
import json
import os
import resource
import signal
import time
import zlib
from pathlib import Path

import numpy as np

from autotrader.research_dev.phase1c4.final import kernel


class BudgetStop(RuntimeError):
    pass


def endpoint_names(spec):
    return ("power" if spec["effect"] else "size", "coverage_two", "coverage_one", "refused")


def encode_flags(flags: bytes) -> str:
    return base64.b64encode(zlib.compress(bytes(flags), 9)).decode("ascii")


def decode_flags(text: str) -> bytes:
    return zlib.decompress(base64.b64decode(text, validate=True))


def count_flags(flags: np.ndarray, spec) -> dict:
    return {key: int(np.count_nonzero(flags & (1 << bit))) for bit, key in enumerate(endpoint_names(spec))}


def dir_bytes(path: Path) -> int:
    return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())


def atomic_write_json(path: Path, obj) -> None:
    path = Path(path)
    data = json.dumps(obj, sort_keys=True, allow_nan=False).encode()
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load_cell(path: Path, spec, provenance):
    """(flags, state) from a checkpoint, or (empty, None). Any inconsistency raises."""
    if not path.exists():
        return np.zeros(0, np.uint8), None
    state = json.loads(path.read_text())
    if state["spec"] != spec or state["provenance"] != provenance:
        raise ValueError(f"{path.name}: resume provenance mismatch")
    flags = np.frombuffer(decode_flags(state["trial_flags_zlib_b64"]), np.uint8)
    if (len(flags) != state["next_replication"] or len(flags) > spec["replications"]
            or (len(flags) % kernel.BLOCK and len(flags) != spec["replications"])
            or ((flags > 7) & (flags != 8)).any() or count_flags(flags, spec) != state["counts"]):
        raise ValueError(f"{path.name}: checkpoint counts disagree with trial evidence")
    return flags.copy(), state


def init(cpu_cap: int) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_cap, cpu_cap + 5))  # backstop; the parent monitor is primary


def run_cell(index: int, spec: dict, master: int, out: Path, provenance: dict, storage_cap: int,
             params: dict, crit: tuple, max_blocks: int | None = None) -> dict:
    """Run (or resume) one cell block by block. Returns {'index', 'trials', 'cpu'} for this call."""
    path = Path(out) / "cells" / f"{index:04}.json"
    flags, state = load_cell(path, spec, provenance)
    nu, c1, c2 = crit
    cpu0 = time.process_time()
    cpu_prev = state["cpu_seconds"] if state else 0.0
    truth = spec["null"] + spec["effect"]
    reps = spec["replications"]
    done_here = 0
    for block in range(len(flags) // kernel.BLOCK, -(-reps // kernel.BLOCK)):
        if max_blocks is not None and done_here >= max_blocks * kernel.BLOCK:
            break
        rng = kernel.block_rng(master, index, block)
        size = min(kernel.BLOCK, reps - block * kernel.BLOCK)
        parts = []
        for start in range(0, size, kernel.SUB_BATCH):
            rows = min(kernel.SUB_BATCH, size - start)
            x = kernel.draw(spec["case"], spec["n"], rows, rng, params) + truth
            parts.append(kernel.trial_flags(x, spec["estimand"], spec["null"], truth, nu, c1, c2))
        flags = np.concatenate([flags, *parts])
        done_here += size
        state = {"spec": spec, "index": index, "provenance": provenance, "next_replication": int(len(flags)),
                 "counts": count_flags(flags, spec), "trial_flags_zlib_b64": encode_flags(flags.tobytes()),
                 "cpu_seconds": round(cpu_prev + time.process_time() - cpu0, 4)}
        if dir_bytes(Path(out)) + len(state["trial_flags_zlib_b64"]) + 4096 > storage_cap:
            raise BudgetStop("storage cap reached before checkpoint write")
        atomic_write_json(path, state)
    return {"index": index, "trials": done_here, "cpu": time.process_time() - cpu0}
