"""Shared Phase 1C.5 helpers: seeds, ledger, D2 statistics, Bartlett LRV, CP bounds, data draws."""

from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np
from scipy import stats

from autotrader.research_dev.phase1c4 import dgp as dev_dgp
from autotrader.research_dev.phase1c4.evidence import CpuLedger, atomic_write_json, cp_lower, cp_upper  # noqa: F401
from autotrader.research_dev.phase1c4.final import kernel
from autotrader.research_dev.phase1c4.final.ewc import degrees_of_freedom
from autotrader.research_dev.phase1c5 import prereg

RESULTS = Path(__file__).resolve().parent / "results"
IN_SCOPE_CASES = ("iid", "ar_pos", "ar_neg", "arma_neg", "arma_pos", "ar2", "ma_pos", "ma_neg", "ar_t9", "garch")


def rng(stage: str, *index: int) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(
        [prereg.DEV_SEED, prereg.STAGE[stage], *[int(i) for i in index]])))


def ledger() -> CpuLedger:
    return CpuLedger(RESULTS / "cpu_ledger.json", prereg.BUDGET["cpu_seconds"], prereg.BUDGET["stop_new_jobs_above"])


def draw(case: str, n: int, rows: int, g: np.random.Generator) -> np.ndarray:
    """Unit-variance, mean-zero series (rows, n): in-scope cases use the 1C.4 confirmation generator."""
    if case in IN_SCOPE_CASES:
        from autotrader.research_dev.phase1c4.final import generator
        return generator.draw(case, n, rows, g)
    return dev_dgp.draw(case, n, rows, g)


def ewc_nu(n: int) -> int:
    return degrees_of_freedom(n)


def ewc_lrv(u: np.ndarray, nu: int) -> np.ndarray:
    """EWC long-run variance of each row of ``u`` (rows, n); invariant to the row mean."""
    lam = u @ kernel.cosine_basis(u.shape[-1], nu)
    return (lam * lam).mean(axis=-1)


def d2_t(x: np.ndarray, estimand: str, null: float = 0.0):
    """D2 t-statistic (rows,), its degrees of freedom, estimate and se (NaN for refusals)."""
    n = x.shape[-1]
    nu = ewc_nu(n)
    est, se = kernel.inference(np.asarray(x, dtype=float), estimand, nu)
    return (est - null) / se, nu, est, se


def d2_pvalue(x: np.ndarray, estimand: str = "mean", null: float = 0.0) -> np.ndarray:
    t, nu, *_ = d2_t(x, estimand, null)
    p = stats.t.sf(t, nu)
    return np.where(np.isfinite(p), p, 1.0)  # refusal never rejects


def bartlett_lrv(u: np.ndarray, lag: int) -> np.ndarray:
    """Bartlett LRV of each row of ``u`` (centred here)."""
    u = u - u.mean(axis=-1, keepdims=True)
    n = u.shape[-1]
    v = np.einsum("...i,...i->...", u, u) / n
    for k in range(1, lag + 1):
        v = v + 2 * (1 - k / (lag + 1)) * np.einsum("...i,...i->...", u[..., k:], u[..., :-k]) / n
    return v


def rate_summary(k: int, n: int) -> dict:
    p = k / n if n else float("nan")
    return {"count": int(k), "N": int(n), "rate": p, "mc_se": math.sqrt(max(p * (1 - p), 0) / n) if n else float("nan"),
            "cp95_upper": cp_upper(int(k), int(n), .05) if n else float("nan"),
            "cp95_lower": cp_lower(int(k), int(n), .05) if n else float("nan")}


class Timer:
    def __enter__(self):
        self.t0 = time.process_time()
        return self

    def __exit__(self, *exc):
        self.seconds = time.process_time() - self.t0
