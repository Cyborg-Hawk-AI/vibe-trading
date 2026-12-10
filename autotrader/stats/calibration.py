"""Workstream H: empirical calibration of every inferential method against known DGPs.

Tolerances, replication counts, sample sizes, cases and seeds come only from the
committed protocol (``PROTOCOL['calibration']``). Required in-assumption cases
determine authority; stress cases are documented and confer none.
Run: ``python -m autotrader.stats.calibration <out_dir> [workers]``.
"""

from __future__ import annotations

import json
import math
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from scipy import signal as sps
from scipy import stats

from autotrader.stats import inference as I
from autotrader.stats import multiplicity as M
from autotrader.stats import overfitting as O
from autotrader.stats.power import iid_power
from autotrader.stats.protocol import PROTOCOL, protocol_digest
from autotrader.stats.returns import StatisticalRefusal, andrews_bandwidth, newey_west_bandwidth

CAL = dict(PROTOCOL["calibration"])
CAL["required_cases_dgp"] = [c.replace("ar1_+", "ar1_") for c in CAL["required_cases"]]
ALPHA = CAL["nominal_alpha"]
BASE_SEED = CAL["seeds"]["base"]
B_CAL = CAL["bootstrap_resamples_in_calibration"]
METHODS = ("hac_mean_t", "stationary_bootstrap_mean", "hac_sharpe")


def cell_seed(key: str, base: int = BASE_SEED) -> int:
    return (base * 1_000_003 + zlib.crc32(key.encode())) % (2 ** 63)


# ---------------------------------------------------------------- data-generating processes (unit variance)

def dgp(case: str, n: int, rng: np.random.Generator) -> np.ndarray:
    if case == "iid_gaussian":
        return rng.normal(size=n)
    if case.startswith("student_t"):
        df = int(case[len("student_t"):])
        return rng.standard_t(df, n) / math.sqrt(df / (df - 2))
    if case.startswith("ar1_"):
        rho = float(case[4:])
        e = rng.normal(size=n) * math.sqrt(1 - rho ** 2)
        e[0] = rng.normal()
        return sps.lfilter([1.0], [1.0, -rho], e)
    if case.startswith("garch_"):
        a, b = (float(v) for v in case.split("_")[1:])
        burn, omega = 300, 1 - a - b
        z = rng.normal(size=n + burn)
        x = np.empty(n + burn)
        h = 1.0
        for t in range(n + burn):
            x[t] = math.sqrt(h) * z[t]
            h = omega + a * x[t] ** 2 + b * h
        return x[burn:]
    if case == "regime_switch":
        state, out = 0, np.empty(n)
        vols = (0.5, 1.6)
        for t in range(n):
            if rng.random() < 0.02:
                state = 1 - state
            out[t] = vols[state] * rng.normal()
        return out / math.sqrt((0.25 + 2.56) / 2)
    if case == "nonstationary_drift":
        return rng.normal(size=n) + np.linspace(-0.15, 0.15, n)
    raise ValueError(case)


def _run_test(method, x, delta, seed, **kw):
    if method == "hac_mean_t":
        return I.hac_mean_test(x, delta, **kw)
    if method == "stationary_bootstrap_mean":
        return I.bootstrap_mean_test(x, delta, resamples=B_CAL, seed=seed, **kw)
    return I.hac_sharpe_test(x, 0.0, **kw)


def size_power_cell(spec: dict) -> dict:
    """Rejection rate and CI coverage for one (method, case, n, effect, setting) cell."""
    method, case, n, effect = spec["method"], spec["case"], spec["n"], spec["effect"]
    reps = CAL["replications"]["bootstrap" if method == "stationary_bootstrap_mean" else "analytic"]
    seed = cell_seed(json.dumps(spec, sort_keys=True), spec.get("base", BASE_SEED))
    rng = np.random.default_rng(seed)
    rejections = covered = refused = 0
    estimates = []
    for rep in range(reps):
        x = dgp(case, n, rng) + effect
        kw = {}
        if spec.get("bandwidth") is not None:
            bw = spec["bandwidth"]
            kw["bandwidth"] = {"nw": newey_west_bandwidth(n), "andrews": andrews_bandwidth(x), "zero": 0,
                               "double": 2 * newey_west_bandwidth(n)}[bw]
        if spec.get("block") is not None:
            kw["block"] = None if spec["block"] == "pw" else float(spec["block"])
        try:
            out = _run_test(method, x, 0.0, seed + rep, **kw)
        except StatisticalRefusal:
            refused += 1
            continue
        rejections += out["p_value"] <= ALPHA
        lo, hi = out["ci"]
        covered += lo <= effect <= hi    # unit variance: true mean and true Sharpe both equal ``effect``
        estimates.append(out["estimate"])
    done = reps - refused
    rate = rejections / done if done else float("nan")
    coverage = covered / done if done else float("nan")
    return dict(spec, replications=reps, completed=done, refused=refused, seed=seed, rejection_rate=rate,
                rejection_se=math.sqrt(rate * (1 - rate) / done) if done else float("nan"),
                coverage=coverage, mean_estimate=float(np.mean(estimates)) if estimates else float("nan"),
                bias=float(np.mean(estimates) - effect) if estimates else float("nan"))


def multiplicity_cell(spec: dict) -> dict:
    """FWER of fixed-family corrections under a complete null with correlated strategies."""
    reps, n, m, corr = CAL["replications"]["multiplicity"], spec["n"], spec["strategies"], spec["correlation"]
    seed = cell_seed(json.dumps(spec, sort_keys=True))
    rng = np.random.default_rng(seed)
    errors = {"unadjusted": 0, "bonferroni": 0, "holm": 0, "romano_wolf": 0, "bh_prds": 0, "by": 0}
    for rep in range(reps):
        common = rng.normal(size=(n, 1))
        x = math.sqrt(corr) * common + math.sqrt(1 - corr) * rng.normal(size=(n, m))
        p = np.array([stats.t.sf(np.mean(c) / (np.std(c, ddof=1) / math.sqrt(n)), n - 1) for c in x.T])
        errors["unadjusted"] += (p <= ALPHA).any()
        errors["bonferroni"] += (M.bonferroni(p) <= ALPHA).any()
        errors["holm"] += (M.holm(p) <= ALPHA).any()
        errors["bh_prds"] += (M.benjamini_hochberg(p, dependence="prds") <= ALPHA).any()
        errors["by"] += (M.benjamini_yekutieli(p) <= ALPHA).any()
        errors["romano_wolf"] += (M.romano_wolf(x, resamples=B_CAL, seed=seed + rep, block=1.0)["adjusted_p"]
                                  <= ALPHA).any()
    return dict(spec, replications=reps, seed=seed, **{f"fwer_{k}": v / reps for k, v in errors.items()})


def dsr_cell(spec: dict) -> dict:
    """False-positive rate of DSR (and naive PSR) after selecting the best of N pure-noise strategies."""
    reps, n, m = CAL["replications"]["dsr"], spec["n"], spec["strategies"]
    seed = cell_seed(json.dumps(spec, sort_keys=True))
    rng = np.random.default_rng(seed)
    dsr_fp = psr_fp = 0
    for _ in range(reps):
        x = rng.normal(size=(n, m)) if spec["case"] == "iid_gaussian" else np.column_stack(
            [dgp(spec["case"], n, rng) for _ in range(m)])
        sharpes = x.mean(axis=0) / x.std(axis=0, ddof=1)
        best = x[:, int(np.argmax(sharpes))]
        dsr_fp += O.deflated_sharpe_ratio(best, sharpes, m)["dsr"] > 1 - ALPHA
        mom = O.moments(best)
        psr_fp += O.probabilistic_sharpe_ratio(sharpes.max(), 0.0, n, mom["skew"], mom["kurtosis"]) > 1 - ALPHA
    return dict(spec, replications=reps, seed=seed, false_positive_dsr=dsr_fp / reps,
                false_positive_naive_psr=psr_fp / reps)


def pbo_cell(spec: dict) -> dict:
    reps, n, m = CAL["replications"]["pbo"], spec["n"], spec["strategies"]
    seed = cell_seed(json.dumps(spec, sort_keys=True))
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(reps):
        x = rng.normal(size=(n, m))
        if spec["planted_sharpe_per_period"]:
            x[:, 0] += spec["planted_sharpe_per_period"]
        values.append(O.probability_of_backtest_overfitting(x)["pbo"])
    return dict(spec, replications=reps, seed=seed, mean_pbo=float(np.mean(values)),
                pbo_se=float(np.std(values, ddof=1) / math.sqrt(reps)))


def adaptive_cell(spec: dict) -> dict:
    """Sequential search: try null strategies until p <= alpha or the budget is spent."""
    reps, n, budget = CAL["replications"]["analytic"], spec["n"], spec["budget"]
    seed = cell_seed(json.dumps(spec, sort_keys=True))
    rng = np.random.default_rng(seed)
    naive = corrected = budgeted = 0
    for _ in range(reps):
        for tried in range(1, budget + 1):
            p = I.hac_mean_test(rng.normal(size=n))["p_value"]
            if p <= ALPHA:
                naive += 1
                corrected += min(1.0, p * tried) <= ALPHA  # 1C.1: count so far (withdrawn, kept as evidence)
                budgeted += min(1.0, p * max(budget, tried)) <= ALPHA  # 1C.2: predeclared budget
                break
    return dict(spec, replications=reps, seed=seed, false_discovery_naive=naive / reps,
                false_discovery_cumulative_bonferroni=corrected / reps,
                false_discovery_budget_bonferroni=budgeted / reps)


def signal_cell(spec: dict) -> dict:
    reps, n = CAL["replications"]["signal"], spec["n"]
    seed = cell_seed(json.dumps(spec, sort_keys=True))
    rng = np.random.default_rng(seed)
    rejections = 0
    for rep in range(reps):
        s = sps.lfilter([1.0], [1.0, -0.5], rng.normal(size=n))
        asset = 0.01 * dgp(spec["case"], n, rng)

        def run(sig, asset=asset):
            pos = np.sign(np.r_[0.0, sig[:-1]])
            return pos * asset - 0.0001 * np.abs(np.diff(np.r_[0.0, pos]))
        out = I.signal_randomization_test(run, s, min_shift=20, replications=99, seed=seed + rep)
        rejections += out["p_value"] <= ALPHA
    rate = rejections / reps
    return dict(spec, replications=reps, seed=seed, rejection_rate=rate, rejection_se=math.sqrt(rate * (1 - rate) / reps))


# ---------------------------------------------------------------- plan, judgement and report

def plan() -> list[tuple[str, dict]]:
    cells = []
    required, stress = CAL["required_cases"], CAL["stress_cases"]
    for method in METHODS:
        for case in required:
            for n in CAL["sample_sizes"]:
                cells.append(("size_power", {"method": method, "case": case, "n": n, "effect": 0.0,
                                             "role": "required"}))
                for effect in (0.05, 0.1, 0.15):
                    cells.append(("size_power", {"method": method, "case": case, "n": n, "effect": effect,
                                                 "role": "power"}))
        for case in stress:
            case_name, n = ("iid_gaussian", 126) if case == "n_126" else (case, 504)
            cells.append(("size_power", {"method": method, "case": case_name, "n": n, "effect": 0.0,
                                         "role": "stress", "stress_label": case}))
    for bw in ("nw", "andrews", "zero", "double"):
        for case in ("ar1_0.3", "iid_gaussian"):
            cells.append(("size_power", {"method": "hac_mean_t", "case": case, "n": 252, "effect": 0.0,
                                         "role": "sensitivity", "bandwidth": bw}))
    for block in ("pw", 1, 5, 20):
        cells.append(("size_power", {"method": "stationary_bootstrap_mean", "case": "ar1_0.3", "n": 252,
                                     "effect": 0.0, "role": "sensitivity", "block": block}))
    for base in CAL["seeds"]["replicate_sets"][1:]:
        for method in METHODS:
            cells.append(("size_power", {"method": method, "case": "iid_gaussian", "n": 504, "effect": 0.0,
                                         "role": "reproducibility", "base": base}))
    for corr in (0.0, 0.5, 0.9):
        cells.append(("multiplicity", {"n": 504, "strategies": 20, "correlation": corr, "role": "required"}))
    for case in ("iid_gaussian", "student_t5"):
        cells.append(("dsr", {"n": 504, "strategies": 50, "case": case,
                              "role": "required" if case == "iid_gaussian" else "stress"}))
    cells.append(("pbo", {"n": 1000, "strategies": 20, "planted_sharpe_per_period": 0.0, "role": "required"}))
    cells.append(("pbo", {"n": 1000, "strategies": 20, "planted_sharpe_per_period": 0.126, "role": "required"}))
    cells.append(("adaptive", {"n": 252, "budget": 20, "role": "required"}))
    for case in ("iid_gaussian", "garch_0.05_0.90"):
        cells.append(("signal", {"n": 504, "case": case, "role": "required"}))
    # Spec cases use string names; normalise the AR cases to the dgp naming.
    for _, spec in cells:
        if "case" in spec and spec["case"].startswith("ar1_+"):
            spec["case"] = "ar1_" + spec["case"][5:]
    return cells


RUNNERS = {"size_power": size_power_cell, "multiplicity": multiplicity_cell, "dsr": dsr_cell, "pbo": pbo_cell,
           "adaptive": adaptive_cell, "signal": signal_cell}


def _execute(item):
    kind, spec = item
    start = time.time()
    return dict(RUNNERS[kind](spec), kind=kind, seconds=round(time.time() - start, 2))


def size_bound(reps: int) -> float:
    return ALPHA + 3 * math.sqrt(ALPHA * (1 - ALPHA) / reps)


def coverage_bound(reps: int) -> float:
    return 0.95 - 3 * math.sqrt(0.95 * 0.05 / reps)


def judge(rows: list[dict]) -> dict:
    """Apply the predeclared criteria. Returns per-row verdicts and per-method authority."""
    authority, failures = {}, []
    for row in rows:
        verdict = "documented"
        if row["kind"] == "size_power" and row["role"] in ("required", "reproducibility"):
            ok_size = row["rejection_rate"] <= size_bound(row["completed"])
            ok_cov = row["coverage"] >= coverage_bound(row["completed"])
            refused_ok = row["refused"] <= 0.05 * row["replications"]
            verdict = "pass" if ok_size and ok_cov and refused_ok else "fail"
            row["criteria"] = {"size_upper": size_bound(row["completed"]),
                               "coverage_lower": coverage_bound(row["completed"]),
                               "size_ok": ok_size, "coverage_ok": ok_cov, "refusal_ok": refused_ok,
                               "conservative": row["rejection_rate"] < ALPHA / 2}
        elif row["kind"] == "size_power" and row["role"] == "power" and row["case"] == "iid_gaussian" \
                and row["method"] == "hac_mean_t":
            analytic = iid_power(row["effect"], row["n"])
            tol = 3 * math.sqrt(analytic * (1 - analytic) / row["completed"]) + 0.03
            row["analytic_power"] = analytic
            verdict = "pass" if abs(row["rejection_rate"] - analytic) <= tol else "fail"
        elif row["kind"] == "size_power" and row["role"] == "power":
            ok_cov = row["coverage"] >= coverage_bound(row["completed"])
            row["criteria"] = {"coverage_lower": coverage_bound(row["completed"]), "coverage_ok": ok_cov}
            verdict = "pass" if ok_cov else "fail"
        elif row["kind"] == "multiplicity":
            bound = size_bound(row["replications"])
            row["criteria"] = {k: bool(row[f"fwer_{k}"] <= bound) for k in ("bonferroni", "holm", "romano_wolf", "by")}
            verdict = "pass" if all(row["criteria"].values()) else "fail"
        elif row["kind"] == "dsr" and row["role"] == "required":
            verdict = "pass" if row["false_positive_dsr"] <= size_bound(row["replications"]) else "fail"
        elif row["kind"] == "pbo":
            if row["planted_sharpe_per_period"]:
                verdict = "pass" if row["mean_pbo"] <= 0.25 else "fail"
            else:
                verdict = "pass" if abs(row["mean_pbo"] - 0.5) <= 0.10 else "fail"
        elif row["kind"] == "adaptive":
            bound = size_bound(row["replications"])
            row["criteria"] = {"withdrawn_cumulative_count_ok": bool(row["false_discovery_cumulative_bonferroni"] <= bound),
                               "budget_bonferroni_ok": bool(row["false_discovery_budget_bonferroni"] <= bound)}
            verdict = "pass" if row["criteria"]["budget_bonferroni_ok"] else "fail"
        elif row["kind"] == "signal":
            verdict = "pass" if row["rejection_rate"] <= size_bound(row["replications"]) else "fail"
        row["verdict"] = verdict
        method = row.get("method") or row["kind"]
        if verdict == "fail":
            failures.append({k: row.get(k) for k in ("kind", "method", "case", "n", "effect", "role")})
            authority.setdefault(method, {"failed_cells": []})["failed_cells"].append(
                {k: row.get(k) for k in ("case", "n", "effect", "role")})
        else:
            authority.setdefault(method, {"failed_cells": []})
    for method, entry in authority.items():
        entry["status"] = "calibrated" if not entry["failed_cells"] else "calibration_failure_in_listed_cells"
    return {"authority": authority, "failures": failures}


def authority_status(rows: list[dict]) -> dict:
    """Sample sizes at which each test method passed every required and power-coverage cell.

    A method gains inferential authority at n only if all its in-assumption cells at n pass;
    stress, sensitivity and reproducibility rows never grant authority.
    """
    planned = plan()

    def complete_pass(kind, predicate):
        expected = [spec for item_kind, spec in planned if item_kind == kind and predicate(spec)]
        observed = [row for row in rows if row["kind"] == kind and predicate(row)]
        if not expected or len(expected) != len(observed):
            return False
        return all(sum(all(row.get(key) == value for key, value in spec.items())
                       for row in observed) == 1 for spec in expected) and all(
                           row.get("verdict") == "pass" for row in observed)

    passing = {
        method: [n for n in CAL["sample_sizes"] if complete_pass(
            "size_power", lambda row: row["method"] == method and row["n"] == n
            and row["role"] in ("required", "power") and row["case"] in CAL["required_cases_dgp"])]
        for method in METHODS
    }
    others = {kind: "calibrated" if complete_pass(kind, lambda row: row["role"] == "required")
              else "calibration_failure" for kind in ("multiplicity", "dsr", "pbo", "adaptive", "signal")}
    reproducible = all(r["verdict"] == "pass" for r in rows if r["role"] == "reproducibility")
    return {"protocol_version": PROTOCOL["version"], "protocol_sha256": protocol_digest(),
            "passing_sample_sizes": passing, "procedures": others, "seed_replicates_pass": reproducible}


def main(out_dir: Path, workers: int) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    cells = plan()
    started = time.time()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(_execute, cells))
    judged = judge(rows)
    meta = {"protocol_version": PROTOCOL["version"], "protocol_sha256": protocol_digest(), "cells": len(rows),
            "seconds": round(time.time() - started, 1), "numpy": np.__version__}
    (out_dir / "calibration_rows.json").write_text(json.dumps(rows, indent=1, default=float))
    (out_dir / "calibration_status.json").write_text(json.dumps(authority_status(rows), indent=1))
    (out_dir / "calibration_summary.json").write_text(json.dumps(dict(meta, **judged), indent=1, default=float))
    print(json.dumps(dict(meta, failures=len(judged["failures"])), default=float))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 4))
