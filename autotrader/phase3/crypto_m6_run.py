"""Execute the registered PC-M6-001 protocol on the registered snapshot. Results stay local (founder-only data).

  python -m autotrader.phase3.crypto_m6_run --snapshot DIR --registration autotrader/phase3/registrations/PC-M6-001.json \
      --out ~/projects/astrid-research/results/PC-M6-001

Refuses to run unless the registration file equals the code's registration() (no post-hoc edits) and the snapshot
identity matches. Every configuration is evaluated and kept, including failures.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

from autotrader.phase3 import candidates, crypto_m6 as M, decay, robustness
from autotrader.stats import multiplicity, overfitting, walkforward


def _sharpe(x):
    sd = np.std(x, ddof=1)
    return float(np.mean(x) / sd * math.sqrt(365)) if sd > 0 else 0.0


def build(p, feat, cfg, *, delay=0, close=None):
    q = p if close is None else M.Panel(p.dates, p.symbols, p.open, close, p.dollar_volume)
    sig = M.signal(q, cfg["signal"], cfg["lookback"], delay=delay)
    return M.targets(p, feat, sig, cfg["vol_target"])


def leakage_check(p, feat, cfg, fixed, k, cut: int, seed: int) -> bool:
    """Perturb every price after `cut`; weights and returns before `cut` must be bit-identical."""
    rng = np.random.default_rng(seed)
    noise = np.exp(rng.normal(0, .05, p.close.shape))
    noise[:cut] = 1.0
    q = M.Panel(p.dates, p.symbols, p.open * noise, p.close * noise, p.dollar_volume)
    fq = M.features(q)
    w0, w1 = build(p, feat, cfg), build(q, fq, cfg)
    return bool(np.array_equal(w0[:cut], w1[:cut]))


def run(snapshot_dir: Path | None, registration_path: Path, out: Path, *, frame=None) -> dict:
    """frame is only for synthetic tests; real runs always load the registered snapshot."""
    from autotrader.research_snapshot import load_snapshot
    t_start = time.process_time()
    reg = json.loads(registration_path.read_text())
    if reg != json.loads(json.dumps(M.registration())):
        raise SystemExit("Registration file differs from the code's registration(): refusing (no post-hoc changes)")
    if frame is None:
        frame = load_snapshot(snapshot_dir, M.SNAPSHOT_SHA256, "crypto/spot_bars/daily")
    p = M.panel_from_frame(frame)
    feat = M.features(p)
    fixed, k = M.cost_rates(p, feat)
    hyps = reg["hypotheses"]
    T = p.open.shape[0]
    rows = np.arange(M.WARMUP, T - 1)

    # ---- every configuration, full timeline, all cost multipliers and the delayed-execution stress
    sims = {}
    for h in hyps:
        c = h["config"]
        w = build(p, feat, c)
        wd = build(p, feat, c, delay=1)
        sims[h["id"]] = {"cfg": c, **{f"x{m}": M.simulate(p, w, c["horizon"], fixed, k, mult=m) for m in M.COST_MULTIPLIERS},
                         "delay": M.simulate(p, wd, c["horizon"], fixed, k), "w": w}
    bench = {}
    for name, kind, only, hz in (("PASSIVE_EW", "long", None, 7), ("BTC_BH", "long", ["BTC/USD"], 7),
                                 ("REVERSAL5_BASELINE", "reversal5", None, 1)):
        sig = M.signal(p, kind, 5 if kind == "reversal5" else 1)
        w = M.targets(p, feat, sig, 0.0, only=only)
        bench[name] = M.simulate(p, w, hz, fixed, k)
    market = bench["PASSIVE_EW"]["gross"]

    # ---- walk-forward splits on evaluation rows, nested selection on training net Sharpe (1x)
    n = len(rows)
    selected = []
    # purge = embargo = the largest horizon, so every configuration shares one set of test rows
    splits = walkforward.chronological_splits(n, test_size=M.WF["test_size"], min_train=M.WF["min_train"],
                                              horizon=max(M.HORIZONS), embargo=max(M.HORIZONS))
    wf_net, wf_gross, wf_turn, test_idx = [], [], [], []
    for s in splits:
        tr = s.train_rows(max(M.HORIZONS))
        best = max(hyps, key=lambda h: _sharpe(sims[h["id"]]["x1"]["net"][tr]))
        te = np.arange(*s.test)
        selected.append({"fold": s.fold, "train_rows": [int(tr[0]), int(tr[-1])], "test": list(s.test), "selected": best["id"],
                         "config": best["config"]})
        wf_net.append(sims[best["id"]]["x1"]["net"][te])
        wf_gross.append(sims[best["id"]]["x1"]["gross"][te])
        wf_turn.append(sims[best["id"]]["x1"]["turnover"][te])
        test_idx.append(te)
    te = np.concatenate(test_idx)
    wf = {"net": np.concatenate(wf_net), "gross": np.concatenate(wf_gross), "turnover": np.concatenate(wf_turn)}

    # ---- family statistics on the common test rows
    ids = [h["id"] for h in hyps]
    oos = {i: sims[i]["x1"]["net"][te] for i in ids}
    tests = {i: M.ewc_mean_test(oos[i]) for i in ids}
    tests["PC-M6-001-WF"] = M.ewc_mean_test(wf["net"])
    alphas = {i: M.jensen_alpha(oos[i], market[te]) for i in ids}
    alphas["PC-M6-001-WF"] = M.jensen_alpha(wf["net"], market[te])
    names = ids + ["PC-M6-001-WF"]
    by = multiplicity.benjamini_yekutieli([tests[i]["p_one_sided"] for i in names])
    bh = multiplicity.benjamini_hochberg([tests[i]["p_one_sided"] for i in names], dependence="prds")
    by_alpha = multiplicity.benjamini_yekutieli([alphas[i]["p_one_sided"] for i in names])
    trial_sharpes = np.array([np.mean(oos[i]) / np.std(oos[i], ddof=1) for i in ids])
    full = np.column_stack([sims[i]["x1"]["net"] for i in ids])
    pbo = overfitting.probability_of_backtest_overfitting(full, blocks=M.PBO_BLOCKS, max_combinations=20_000)
    labels = robustness.ex_ante_vol_regimes(market)[te]

    # forward returns panel for decay diagnostics (open t -> open t+1), aligned to signal rows
    with np.errstate(all="ignore"):
        earned = np.vstack([p.open[1:] / p.open[:-1] - 1, np.full((1, p.open.shape[1]), np.nan)])
    fwd = np.vstack([np.full((1, p.open.shape[1]), np.nan), earned[:-1]])   # fwd[t+1] = return earned by row t's position

    def dossier(name, net, gross, turnover, cfg_for_stability, sig_cfg, x2_net):
        mc = robustness.monte_carlo(net, resamples=M.MC_RESAMPLES, seed=M.SEED, periods_per_year=365)
        reg_perf = robustness.regime_performance(net, labels)
        dsr = overfitting.deflated_sharpe_ratio(net, trial_sharpes, trials=len(names))
        # stability: grid neighbours (adjacent lookback, same signal / vol target / horizon), test-row Sharpe
        stab = {"retention": None, "sign_share": None}
        if cfg_for_stability is not None:
            Ls = M.GRID["lookback"]
            own = _sharpe(oos[cfg_for_stability["id"]])
            j = Ls.index(cfg_for_stability["config"]["lookback"])
            nb = [h for h in hyps if all(h["config"][q] == cfg_for_stability["config"][q] for q in ("signal", "vol_target", "horizon"))
                  and abs(Ls.index(h["config"]["lookback"]) - j) == 1]
            sh = [_sharpe(oos[h["id"]]) for h in nb]
            stab = {"retention": float(np.median([s / own for s in sh])) if own > 0 else 0.0,
                    "sign_share": float(np.mean([np.sign(s) == np.sign(own) for s in sh]))}
        # decay: IC of the signal vs forward single-period returns, lags 1..20
        sig = M.signal(p, sig_cfg["signal"], sig_cfg["lookback"])[M.WARMUP:T - 1][te]
        ic = decay.ic_by_horizon(sig, fwd[M.WARMUP:T - 1][te], range(1, 21))
        hl = decay.half_life(ic)
        # capacity: binding asset at average weights; edge per round trip from gross mean and turnover
        ann_gross = float(np.mean(gross) * 365)
        trips = float(np.sum(turnover) / len(turnover) * 365 / 2)
        cap = {"capacity_usd": 0.0, "binding": "non-positive gross edge"}
        if ann_gross > 0 and trips > 0:
            edge_bps = 1e4 * ann_gross / trips
            caps = []
            aw = sims[sig_cfg["id"]]["x1"]["avg_weight"]
            for a, sym in enumerate(p.symbols):
                wbar = float(aw[a])
                if wbar < 0.005:
                    continue
                adv = float(np.nanmedian(feat["adv"][M.WARMUP:, a]))
                sg = float(np.nanmedian(feat["sigma"][M.WARMUP:, a])) / math.sqrt(365)
                price = float(np.nanmedian(p.close[M.WARMUP:, a]))
                if not (adv > 0 and sg > 0 and price > 0):
                    continue
                cls = "CRYPTO_MAJOR" if sym in M.MAJORS else "CRYPTO_ALT"
                ca = M.economics.capacity(cls, "ALPACA_CRYPTO", edge_bps=edge_bps, adv_dollars=adv, sigma_daily=sg,
                                          price=price)
                caps.append((ca["capacity_usd"] / wbar, sym, ca["binding"]))   # AUM at which this asset binds
            if caps:
                cmin = min(caps)
                cap = {"capacity_usd": float(cmin[0]), "binding": f"{cmin[1]}: {cmin[2]}", "edge_bps_per_round_trip": edge_bps}
        d = {"net_sharpe_annual": _sharpe(net), "stress_2x_net_sharpe": _sharpe(x2_net),
             "fdr_adjusted_p": float(by[names.index(name)]), "dsr": float(dsr["dsr"]), "pbo": float(pbo["pbo"]),
             "stability_retention": stab["retention"], "stability_sign_share": stab["sign_share"],
             "mc_sharpe_p05": mc["sharpe_p05"], "mc_p_drawdown_gt_25": mc["p_drawdown_gt_limit"],
             "regime_positive_share": reg_perf["positive_share"], "regime_worst_t": reg_perf["worst_t"],
             "capacity_usd": cap["capacity_usd"], "half_life_periods": (hl.get("half_life") if hl.get("half_life") is not None else 0.0),
             "rebalance_periods": sig_cfg["horizon"], "gross_only": False, "holdout_accessed": False,
             "unregistered_configuration": False, "leakage_check_failed": not leakage_check(p, feat, sig_cfg, fixed, k, M.WARMUP + int(te[0]), M.SEED),
             "data_use_class": "founder-only", "audience": "founder-only"}
        gate = candidates.evaluate(d)
        a_p = float(by_alpha[names.index(name)])
        status = "EXPLORATORY_PROMISING" if gate["decision"] == "eligible_for_holdout" and a_p <= .05 else "EXPLORATORY_REJECTED"
        reasons = gate["reasons"] + [f"incomplete: {m}" for m in gate["missing"]]
        if gate["decision"] == "eligible_for_holdout" and a_p > .05:
            reasons.append(f"no incremental alpha vs passive crypto (BY-adjusted p {a_p:.3f})")
        return {"status": status, "reasons": reasons, "gate": gate, "dossier": d, "monte_carlo": mc, "regimes": reg_perf,
                "dsr": dsr, "ic": ic, "half_life": hl, "capacity": cap, "alpha_by_adjusted_p": a_p,
                "ewc_test": tests[name], "fdr_bh_p": float(bh[names.index(name)]), "jensen": alphas[name]}

    results = {}
    for h in hyps:
        s = sims[h["id"]]
        results[h["id"]] = {"config": h["config"], "perf_net": M.perf(oos[h["id"]], s["x1"]["turnover"][te]),
                            "perf_gross": M.perf(s["x1"]["gross"][te]),
                            "sharpe_by_cost_multiple": {m: _sharpe(s[f"x{m}"]["net"][te]) for m in M.COST_MULTIPLIERS},
                            "sharpe_delayed_1d": _sharpe(s["delay"]["net"][te]), "forced_exits": s["x1"]["forced_exits"],
                            **dossier(h["id"], oos[h["id"]], s["x1"]["gross"][te], s["x1"]["turnover"][te], h,
                                      {**h["config"], "id": h["id"]}, s["x2"]["net"][te])}
    # WF candidate: stability and decay judged on the configuration chosen in the last fold
    last = next(h for h in hyps if h["id"] == selected[-1]["selected"])
    x2_parts = [sims[sel["selected"]]["x2"]["net"][np.arange(*sel["test"])] for sel in selected]
    results["PC-M6-001-WF"] = {"config": "walk-forward selection", "folds": selected,
                               "perf_net": M.perf(wf["net"], wf["turnover"]), "perf_gross": M.perf(wf["gross"]),
                               **dossier("PC-M6-001-WF", wf["net"], wf["gross"], wf["turnover"], last,
                                         {**last["config"], "id": last["id"]}, np.concatenate(x2_parts))}

    # ---- robustness extras for the WF candidate and the best single configuration
    best_id = max(ids, key=lambda i: _sharpe(oos[i]))
    rng = np.random.default_rng(M.SEED)
    wbest = sims[best_id]["w"]
    expo = (wbest[M.WARMUP:T - 1][te] > 0).mean(0)
    ctrl = []
    for _ in range(M.RANDOM_CONTROLS):
        sig = (rng.random(p.open.shape) < expo[None, :]).astype(float)
        wc = M.targets(p, feat, sig, sims[best_id]["cfg"]["vol_target"])
        ctrl.append(_sharpe(M.simulate(p, wc, sims[best_id]["cfg"]["horizon"], fixed, k)["net"][te]))
    pert = []
    for j in range(M.PERTURBATIONS):
        noise = np.exp(np.random.default_rng(M.SEED + j).normal(0, .005, p.close.shape))
        wq = build(p, feat, sims[best_id]["cfg"], close=p.close * noise)
        pert.append(_sharpe(M.simulate(p, wq, sims[best_id]["cfg"]["horizon"], fixed, k)["net"][te]))
    loo = {}
    for a, sym in enumerate(p.symbols):
        keep = [s for s in p.symbols if s != sym]
        sig = M.signal(p, sims[best_id]["cfg"]["signal"], sims[best_id]["cfg"]["lookback"])
        wl = M.targets(p, feat, sig, sims[best_id]["cfg"]["vol_target"], only=keep)
        loo[sym] = _sharpe(M.simulate(p, wl, sims[best_id]["cfg"]["horizon"], fixed, k)["net"][te])
    years = p.dates[M.WARMUP:T - 1][te].astype("datetime64[Y]").astype(int) + 1970
    sub = {int(y): {"wf_sharpe": _sharpe(wf["net"][years == y]), "passive_sharpe": _sharpe(market[te][years == y]),
                    "n": int((years == y).sum())} for y in np.unique(years)}
    extras = {"best_single_configuration": best_id,
              "randomized_exposure_controls": {"candidate_sharpe": _sharpe(oos[best_id]), "controls": len(ctrl),
                                               "p_controls_ge_candidate": float(np.mean(np.array(ctrl) >= _sharpe(oos[best_id]))),
                                               "control_p50": float(np.median(ctrl))},
              "price_perturbation_0p5pct": {"sharpe_min": float(min(pert)), "sharpe_median": float(np.median(pert)),
                                            "sharpe_max": float(max(pert))},
              "leave_one_asset_out_sharpe": loo, "subperiods": sub}
    benches = {b: {"perf_net": M.perf(v["net"][te], v["turnover"][te]), "perf_gross": M.perf(v["gross"][te])}
               for b, v in bench.items()}
    benches["CASH"] = {"perf_net": {"sharpe": 0.0, "mean_daily": 0.0}}
    power = {"n_test_rows": int(len(te)), "family_tests": len(names),
             "mde_daily_passive_single_test": M.mde(market[te]),
             "mde_daily_passive_bonferroni_family": M.mde(market[te], tests=len(names)),
             "mde_daily_wf_single_test": M.mde(wf["net"])}
    status_counts = {}
    for v in results.values():
        status_counts[v["status"]] = status_counts.get(v["status"], 0) + 1
    out_doc = {"family": M.FAMILY, "registration_sha256": reg["sha256"], "snapshot_sha256": M.SNAPSHOT_SHA256,
               "test_period": [str(p.dates[M.WARMUP + int(te[0])]), str(p.dates[M.WARMUP + int(te[-1])])],
               "universe": p.symbols, "pbo": pbo, "power": power, "benchmarks": benches, "candidates": results,
               "robustness": extras, "status_counts": status_counts, "trials_counted": len(names),
               "cpu_seconds": time.process_time() - t_start}
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(out_doc, indent=1, sort_keys=True, default=float) + "\n")
    return out_doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--snapshot", type=Path, required=True)
    ap.add_argument("--registration", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    d = run(a.snapshot, a.registration, a.out)
    print(json.dumps({"status_counts": d["status_counts"], "trials": d["trials_counted"], "cpu_s": round(d["cpu_seconds"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
