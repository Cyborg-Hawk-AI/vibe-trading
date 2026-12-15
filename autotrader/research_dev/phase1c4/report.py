"""Tables, paired comparisons and pre-registered classification from stored checkpoints."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from autotrader.research_dev.phase1c4 import methods, registry
from autotrader.research_dev.phase1c4.dgp import IN_SCOPE, STRESS
from autotrader.research_dev.phase1c4.evidence import atomic_write_json
from autotrader.research_dev.phase1c4.study import (
    GAUSSIAN_LINEAR, NON_BOOT, RESULTS, cell_metrics, load, mean_rows_at, null_cells, oracle_power, wilson,
)

NS = registry.SAMPLE_SIZES


def per_cell(data, shifts, estimand, dgps=IN_SCOPE, ns=NS):
    """{cand: [{dgp, n, null, metrics...}]} for effect-0 cells."""
    cands = sorted({c for (e, c, _, _) in data if e == estimand})
    return {c: [{"dgp": d, "n": n, "null": nl, **cell_metrics(r, nl, nl)}
                for d, n, nl, r in null_cells(data, estimand, c, dgps, ns, shifts)] for c in cands}


def paired(data, shifts, estimand, cand, ref, dgps=IN_SCOPE, ns=NS):
    """Per-cell paired difference in rejection and two-sided coverage (cand - ref) with paired SEs."""
    out = []
    a = list(null_cells(data, estimand, cand, dgps, ns, shifts))
    b = {(d, n, nl): r for d, n, nl, r in null_cells(data, estimand, ref, dgps, ns, shifts)}
    for d, n, nl, ra in a:
        rb = b.get((d, n, nl))
        if rb is None or len(rb) != len(ra):
            continue
        oa, ob = methods.outcomes(ra, nl, nl), methods.outcomes(rb, nl, nl)
        row = {"dgp": d, "n": n, "null": nl}
        for key in ("reject", "cover2"):
            diff = oa[key].astype(float) - ob[key].astype(float)
            row[f"d_{key}"] = float(diff.mean())
            row[f"d_{key}_se"] = float(diff.std(ddof=1) / math.sqrt(len(diff)))
        out.append(row)
    return out


def mean_power(data, cand, dgps=GAUSSIAN_LINEAR, ns=NS):
    rows = []
    for d in dgps:
        for n in ns:
            r = data.get(("mean", cand, d, n))
            if r is None:
                continue
            for e in registry.EFFECTS[1:]:
                m = cell_metrics(mean_rows_at(r[:, 0], e), e, 0.0)
                rows.append({"dgp": d, "n": n, "effect": e, "power": m["reject"], "power_se": m["reject_se"],
                             "oracle": oracle_power(d, n, e), "cover2": m["cover2"], "width2": m["width2_mean"]})
    return rows


def sharpe_power(data, shifts, cand, dgps, ns):
    rows = []
    sh = [round(s, 12) for s in shifts]
    for d in dgps:
        for n in ns:
            r = data.get(("sharpe", cand, d, n))
            if r is None:
                continue
            for nl in registry.SHARPE_NULLS:
                for e in registry.EFFECTS:
                    i = sh.index(round(nl + e, 12))
                    m = cell_metrics(r[:, i], nl + e, nl)
                    rows.append({"dgp": d, "n": n, "null": nl, "effect": e, "reject": m["reject"],
                                 "reject_se": m["reject_se"], "cover2": m["cover2"], "cover1": m["cover1"],
                                 "bias": m["bias"], "width2": m["width2_mean"], "N": m["N"]})
    return rows


def classify(cells, power_rows=None, required_n=None):
    """Pre-registered classification from in-scope effect-0 cells (and Gaussian mean power)."""
    reasons, failed = [], []
    for c in cells:
        N = c["N"]
        if required_n and N < required_n:
            reasons.append(f"N {N} < required {required_n} at {c['dgp']} n={c['n']}")
        lo, hi = registry.WINDOWS["size"]
        clo, chi = registry.WINDOWS["coverage"]
        if c["reject"] > hi + 3 * c["reject_se"] or c["reject"] < lo - 3 * c["reject_se"]:
            failed.append(f"size {c['reject']:.4f} {c['dgp']} n={c['n']} null={c['null']:.4f}")
        for key in ("cover2", "cover1"):
            if c[key] < clo - 3 * c[f"{key}_se"] or c[key] > chi + 3 * c[f"{key}_se"]:
                failed.append(f"{key} {c[key]:.4f} {c['dgp']} n={c['n']} null={c['null']:.4f}")
        if not lo <= c["reject"] <= hi:
            reasons.append(f"point size {c['reject']:.4f} outside window {c['dgp']} n={c['n']} null={c['null']:.4f}")
        for key in ("cover2", "cover1"):
            if not clo <= c[key] <= chi:
                reasons.append(f"point {key} {c[key]:.4f} outside window {c['dgp']} n={c['n']} null={c['null']:.4f}")
        if c["refused"] > .005:
            reasons.append(f"refusals {c['refused']:.4f} {c['dgp']} n={c['n']}")
        wl, wh = wilson(c["reject_count"], N)
        fl, fh = registry.CONFIRMATION_FEASIBLE["size"]
        if wh < fl or wl > fh:
            reasons.append(f"size 99% Wilson [{wl:.4f},{wh:.4f}] misses [{fl},{fh}] {c['dgp']} n={c['n']} null={c['null']:.4f}")
        wl, wh = wilson(c["cover2_count"], N)
        fl, fh = registry.CONFIRMATION_FEASIBLE["coverage"]
        if wh < fl or wl > fh:
            reasons.append(f"cov2 99% Wilson [{wl:.4f},{wh:.4f}] misses [{fl},{fh}] {c['dgp']} n={c['n']} null={c['null']:.4f}")
    for p in power_rows or []:
        if p["effect"] in (.10, .15) and p["power"] < p["oracle"] - .05:
            reasons.append(f"power {p['power']:.3f} < oracle-.05 ({p['oracle']:.3f}) {p['dgp']} n={p['n']} e={p['effect']}")
    status = "failed" if failed else ("development-supported" if not reasons else "exploratory")
    return {"status": status, "failed_cells": failed, "unmet_conditions": reasons}


def projected_confirmation_pass(cells, reps=35_000, total_cells=360):
    """Plug-in probability that every effect-0 size and coverage endpoint passes a 1C.3-style
    simultaneous Clopper–Pearson confirmation if the true rates equalled these point estimates."""
    from scipy import stats as st
    tail = .05 / (8 * total_cells)

    def pass_prob(p, window):
        ks = np.arange(reps + 1)
        lo = np.where(ks > 0, st.beta.ppf(tail, np.maximum(ks, 1), reps - ks + 1), 0.0)
        hi = np.where(ks < reps, st.beta.isf(tail, ks + 1, np.maximum(reps - ks, 1)), 1.0)
        ok = (lo >= window[0]) & (hi <= window[1])
        return float(st.binom.pmf(ks[ok], reps, p).sum())

    cache, prob = {}, 1.0
    for c in cells:
        for key, window in (("reject", registry.WINDOWS["size"]), ("cover2", registry.WINDOWS["coverage"]),
                            ("cover1", registry.WINDOWS["coverage"])):
            p = round(c[key], 4)
            if (p, key) not in cache:
                cache[(p, key)] = pass_prob(p, window)
            prob *= cache[(p, key)]
    return prob


def summarize_candidate(cells):
    worst = max(cells, key=lambda c: abs(c["reject"] - .05))
    return {"cells": len(cells), "N_min": min(c["N"] for c in cells),
            "size_min": min(c["reject"] for c in cells), "size_max": max(c["reject"] for c in cells),
            "cov2_min": min(c["cover2"] for c in cells), "cov2_max": max(c["cover2"] for c in cells),
            "refused_max": max(c["refused"] for c in cells),
            "worst_size_cell": f"{worst['dgp']} n={worst['n']} null={worst['null']:.4f}",
            "mean_width2": float(np.mean([c["width2_mean"] for c in cells]))}


def stage_tables(stage, estimand, power=True):
    data, shifts = load(stage)
    sh = shifts.get("sharpe", ())
    cells = per_cell(data, sh, estimand)
    cands = sorted(cells)
    out = {"stage": stage, "estimand": estimand, "candidates": {}}
    for c in cands:
        entry = {"summary": summarize_candidate(cells[c]), "cells": cells[c]}
        if "A" in cands and c != "A":
            entry["paired_vs_A"] = paired(data, sh, estimand, c, "A")
        if estimand == "mean" and power:
            entry["power"] = mean_power(data, c)
        out["candidates"][c] = entry
    return out


def main():
    report = {"registry_sha256": registry.registry_digest()}
    for stage, est in (("stage2", "mean"), ("stage2_sharpe", "sharpe")):
        if (RESULTS / "raw" / stage).exists():
            report[f"{stage}|{est}"] = stage_tables(stage, est)
    final = {}
    for stage in sorted(p.name for p in (RESULTS / "raw").glob("stage4_*")):
        data, shifts = load(stage)
        sh = shifts.get("sharpe", ())
        for est in ("mean", "sharpe"):
            cells = per_cell(data, sh, est)
            for c, cc in cells.items():
                if "power" in stage:
                    final.setdefault(f"{est}|{c}", {})["sharpe_power"] = sharpe_power(data, sh, c, IN_SCOPE, NS)
                    continue
                if not cc:
                    continue
                key = f"{est}|{c}"
                prev = final.get(key, {}).get("cells")
                if prev is None or cc[0]["N"] > prev[0]["N"]:
                    pw = mean_power(data, c) if est == "mean" else None
                    req = (registry.PLAN["stage4"]["non_bootstrap_N"] if c in NON_BOOT else
                           registry.PLAN["stage4"]["mean_bootstrap_N" if est == "mean" else "sharpe_bootstrap_N"])
                    final.setdefault(key, {}).update({
                        "stage": stage, "cells": cc, "summary": summarize_candidate(cc), "power": pw,
                        "classification": classify(cc, pw, req) if c != "Z0" else {"status": "reference"},
                        "projected_35k_confirmation_pass": projected_confirmation_pass(cc)})
    report["stage4"] = final
    for name in ("stage5",):
        if (RESULTS / "raw" / name).exists():
            data, shifts = load(name)
            report[name] = {est: {c: [{"dgp": d, "n": n, **cell_metrics(r, nl, nl)}
                                      for d, n, nl, r in null_cells(data, est, c, tuple(STRESS), (252, 1000), (0.0,))]
                                  for c in sorted({c for (e, c, _, _) in data if e == est})}
                            for est in ("mean", "sharpe")}
    atomic_write_json(RESULTS / "report.json", report)
    return report


if __name__ == "__main__":
    main()
