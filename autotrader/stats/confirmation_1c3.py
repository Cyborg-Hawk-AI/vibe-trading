"""Frozen simulation design and offline, resumable runner for protocol 1C.3."""

import argparse
import base64
import hashlib
import json
import os
import platform
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np
import scipy
from scipy import linalg, signal, stats

from autotrader.stats.returns import StatisticalRefusal
from autotrader.stats.studentized import RESAMPLES, SAMPLE_SIZES, studentized_test

# AR and MA coefficients follow X_t = sum(phi_i X_{t-i}) + e_t + sum(theta_i e_{t-i}).
LINEAR = {
    "iid": ((), ()), "ar_pos": ((.3,), ()), "ar_neg": ((-.3,), ()),
    "arma_neg": ((.5,), (-.4,)), "arma_pos": ((.3,), (.4,)),
    "ar2": ((.65, -.25), ()), "ma_pos": ((), (.55,)), "ma_neg": ((), (-.55,)),
}
REPS = 35_000
ROOT = Path(__file__).resolve().parents[2]


def matrix():
    cells = []
    for case in (*LINEAR, "ar_t9", "garch"):
        for n in SAMPLE_SIZES:
            for estimand, null in (("mean", 0.), ("sharpe", 0.), ("sharpe", .5 / np.sqrt(252))):
                for effect in (0., .05, .10, .15):
                    cells.append({"case": case, "n": n, "estimand": estimand, "null": float(null),
                                  "effect": effect, "replications": REPS})
    return cells


@lru_cache(maxsize=None)
def state_model(case):
    phi, theta = LINEAR[case]
    a, b, c, d = signal.tf2ss(np.pad([1., *theta], (0, max(len(phi) - len(theta), 0))),
                             np.pad([1., *(-np.asarray(phi, dtype=float))], (0, max(len(theta) - len(phi), 0))))
    state_cov = linalg.solve_discrete_lyapunov(a, b @ b.T)
    marginal = (c @ state_cov @ c.T + d @ d.T).item()
    return a, b, c, d.item(), state_cov, marginal


def gaussian_mean_oracle(case, n, effect):
    a, b, c, d, state_cov, marginal = state_model(case)
    direction = a @ state_cov @ c.T + b * d
    variance = 1.
    for k in range(1, n):
        variance += 2 * (1 - k / n) * (c @ direction).item() / marginal
        direction = a @ direction
    return float(stats.norm.sf(stats.norm.isf(.05) - effect * np.sqrt(n / variance)))


def sample(case, n, rng):
    if case == "ar_t9":
        eps = rng.standard_t(9, n + 256) * np.sqrt((7 / 9) * (1 - .3**2))
        return signal.lfilter([1.], [1., -.3], eps)[256:]
    if case == "garch":
        innovations = rng.standard_normal(n + 2000)
        x = np.empty_like(innovations)
        variance = 1.
        for k, innovation in enumerate(innovations):
            x[k] = np.sqrt(variance) * innovation
            variance = .10 + .05 * x[k]**2 + .85 * variance
        return x[2000:]
    a, b, c, d, state_cov, marginal = state_model(case)
    eps = rng.standard_normal(n)
    state = rng.multivariate_normal(np.zeros(len(a)), state_cov)
    x = np.empty(n)
    for k, innov in enumerate(eps):
        x[k] = (c @ state).item() + d * innov
        state = a @ state + b[:, 0] * innov
    return x / np.sqrt(marginal)


def bounds(count, n, tail):
    """Exact one-sided Clopper–Pearson limits."""
    return (float(stats.beta.ppf(tail, count, n - count + 1)) if count else 0.,
            float(stats.beta.isf(tail, count + 1, n - count)) if count < n else 1.)


def assess(spec, counts):
    n = spec["replications"]
    refused = counts["refused"]
    # Four endpoints × two tails per cell, including conservative unused tails.
    tail = .05 / (8 * len(matrix()))
    rules = {"coverage_two": (.935, .965), "coverage_one": (.935, .965), "refused": (0., .005)}
    rejection = "size" if spec["effect"] == 0 else "power"
    if rejection == "size":
        rules[rejection] = (.04, .06)
    elif spec["estimand"] == "mean" and spec["case"] in LINEAR and spec["effect"] in (.10, .15):
        rules[rejection] = (gaussian_mean_oracle(spec["case"], spec["n"], spec["effect"]) - .05, 1.)
    outputs = {}
    for key, k in counts.items():
        lower, upper = bounds(k, n, tail)
        if key != "refused":
            upper = bounds(k + refused, n, tail)[1]
        target = rules.get(key)
        outputs[key] = {"observed": k / n, "mc_se": float(np.sqrt((k / n) * (1 - k / n) / n)),
                        "simultaneous_interval": [lower, upper], "required": target,
                        "pass": (target[0] <= lower and upper <= target[1]) if target else None}
    return outputs


def run_cell(spec, master, index, path, provenance):
    start = 0
    name = "power" if spec["effect"] else "size"
    flags = bytearray()
    endpoints = (name, "coverage_two", "coverage_one", "refused")
    counts = dict.fromkeys(endpoints, 0)
    if path.exists():
        previous = json.loads(path.read_text())
        if previous["spec"] != spec or previous["provenance"] != provenance:
            raise ValueError("Resume provenance mismatch")
        start, counts = previous["next_replication"], previous["counts"]
        flags = bytearray(base64.b64decode(previous["trial_flags"], validate=True))
        if (len(flags) != start or not 0 <= start <= spec["replications"]
                or any(flag > 8 for flag in flags)
                or any(counts[key] != sum(bool(flag & (1 << bit)) for flag in flags)
                       for bit, key in enumerate(endpoints))):
            raise ValueError("Resume row counts disagree with trial evidence")
    true = spec["null"] + spec["effect"]
    for rep in range(start, spec["replications"]):
        data_seed, draw_seed = np.random.SeedSequence([master, index, rep]).spawn(2)
        try:
            result = studentized_test(sample(spec["case"], spec["n"], np.random.default_rng(data_seed)) + true,
                                      spec["estimand"], spec["null"],
                                      seed=int(draw_seed.generate_state(1, dtype=np.uint64)[0]))
        except StatisticalRefusal:
            flag = 8
        else:
            flag = (int(result["p_value"] <= .05)
                    | (int(result["ci"][0] <= true <= result["ci"][1]) << 1)
                    | (int(result["one_sided_lower"] <= true) << 2))
        flags.append(flag)
        for bit, key in enumerate(endpoints):
            counts[key] += bool(flag & (1 << bit))
        if (rep + 1) % 100 == 0 or rep + 1 == spec["replications"]:
            state = {"spec": spec, "provenance": provenance, "counts": counts, "next_replication": rep + 1,
                     "trial_flags": base64.b64encode(flags).decode("ascii")}
            if rep + 1 == spec["replications"]:
                state["assessment"] = assess(spec, counts)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(state, sort_keys=True, allow_nan=False))
            temp.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--master-seed", required=True, type=int)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--stride", type=int, default=1)
    args = parser.parse_args()
    if args.master_seed < 0 or not 0 <= args.start < args.stride:
        parser.error("Require nonnegative seed and 0 <= start < stride")
    lock = json.loads((ROOT / "autotrader/phase1c3_lock.json").read_text())
    check = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    parent = subprocess.check_output(["git", "rev-parse", "HEAD^"], cwd=ROOT, text=True).strip()
    changes = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT)
    protocol = ROOT / "autotrader/PHASE_1C_PROTOCOL_1C3.md"
    if (changes or parent != lock["implementation_commit"] or hashlib.sha256(protocol.read_bytes()).hexdigest()
            != lock["protocol_sha256"] or matrix() != lock["cells"]):
        raise ValueError("Checkout differs from protocol lock")
    runtime = {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
               "machine": platform.machine()}
    if runtime != lock["runtime"]:
        raise ValueError("Runtime differs from protocol lock")
    provenance = {"lock_commit": check, "master_seed": args.master_seed, "resamples": RESAMPLES,
                  "protocol_sha256": lock["protocol_sha256"], "runtime": runtime}
    args.directory.mkdir(parents=True, exist_ok=True)
    for index in range(args.start, len(lock["cells"]), args.stride):
        lock_path = args.directory / f"{index:04}.running"
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        try:
            run_cell(lock["cells"][index], args.master_seed, index, args.directory / f"{index:04}.json", provenance)
        finally:
            lock_path.unlink()


if __name__ == "__main__":
    main()
