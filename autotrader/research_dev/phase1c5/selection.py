"""C. Adaptive strategy selection: naive, single-use holdout, holdout reuse and full-family max-t."""

from __future__ import annotations

import math

import numpy as np

from autotrader.research_dev.phase1c5 import common, multiplicity, prereg

S = prereg.SELECTION


def returns(K: int, T: int, rho: float, kind: str, planted: float, g: np.random.Generator) -> np.ndarray:
    """(T, K) strategy returns; strategy 0 carries the planted mean."""
    if kind == "ar_pos":
        z = multiplicity.ar03(K + 1, T, g)
    elif kind == "overlap5":  # 5-period overlapping label sums: MA(4), unit variance
        e = g.standard_normal((K + 1, T + 4))
        c = np.cumsum(np.concatenate([np.zeros((K + 1, 1)), e], axis=1), axis=1)
        z = (c[:, 5:] - c[:, :-5]) / math.sqrt(5)
    else:
        raise ValueError(kind)
    x = math.sqrt(rho) * z[0][None, :] + math.sqrt(1 - rho) * z[1:]
    x[0] += planted
    return x.T


def sharpe(x: np.ndarray) -> np.ndarray:
    return x.mean(axis=0) / x.std(axis=0)


def one_dataset(K, rho, kind, planted, g, with_maxt):
    tr, em, ho = S["train"], S["embargo"], S["holdout"]
    x = returns(K, tr + em + ho, rho, kind, planted, g)
    train, hold = x[:tr], x[tr + em:]
    s = sharpe(train)
    pick = int(np.argmax(s))
    out = {"pick": pick}
    out["NAIVE"] = common.d2_pvalue(train[:, pick][None], "mean")[0] <= .05
    out["NAIVE_est"] = float(train[:, pick].mean())
    out["HOLDOUT"] = common.d2_pvalue(hold[:, pick][None], "mean")[0] <= .05
    out["HOLDOUT_est"] = float(hold[:, pick].mean())
    top5 = np.argsort(-s)[:5]
    pick5 = int(top5[np.argmax(sharpe(hold[:, top5]))])
    out["REUSE5"] = common.d2_pvalue(hold[:, pick5][None], "mean")[0] <= .05
    out["REUSE5_pick"] = pick5
    if with_maxt:
        rej = multiplicity.maxt_mbb(x, g)["reject"]
        out["MAXT_any"] = bool(rej.any())
        out["MAXT_false"] = bool(rej[1:].any()) if planted else bool(rej.any())
        out["MAXT_true"] = bool(rej[0]) if planted else False
    return out


def selection_cell(K: int, rho: float, kind: str, scenario: str, N: int, with_maxt: bool = True) -> dict:
    planted = S["scenarios"][scenario]
    with common.Timer() as tm:
        g = common.rng("selection", K, int(rho * 10), S["returns"].index(kind), list(S["scenarios"]).index(scenario))
        rows = [one_dataset(K, rho, kind, planted, g, with_maxt) for _ in range(N)]
    res = {"K": K, "rho": rho, "returns": kind, "scenario": scenario, "N": N, "cpu": tm.seconds}
    truth = lambda r, key: planted if r[key] == 0 else 0.0  # noqa: E731
    for proto, pick_key in (("NAIVE", "pick"), ("HOLDOUT", "pick"), ("REUSE5", "REUSE5_pick")):
        rej = np.array([r[proto] for r in rows])
        correct = np.array([r[pick_key] == 0 for r in rows]) if planted else np.zeros(N, bool)
        false_rej = rej & ~correct
        res[proto] = {"reject": common.rate_summary(int(rej.sum()), N),
                      "false_rejection": common.rate_summary(int(false_rej.sum()), N),
                      "power_correct": float((rej & correct).mean()) if planted else None}
    for proto in ("NAIVE", "HOLDOUT"):
        err = np.array([r[f"{proto}_est"] - truth(r, "pick") for r in rows])
        res[proto]["bias"] = float(err.mean())
        res[proto]["bias_mc_se"] = float(err.std(ddof=1) / math.sqrt(N))
    res["selected_planted_rate"] = float(np.mean([r["pick"] == 0 for r in rows])) if planted else None
    if with_maxt:
        res["MAXT_FULL"] = {"false_rejection": common.rate_summary(sum(r["MAXT_false"] for r in rows), N),
                            "power_true": float(np.mean([r["MAXT_true"] for r in rows])) if planted else None}
    hold = res["HOLDOUT"]
    if planted == 0:
        hold["pass"] = bool(hold["reject"]["rate"] <= .05 + 2 * hold["reject"]["mc_se"]
                            and abs(hold["bias"]) <= 2 * hold["bias_mc_se"])
    return res
