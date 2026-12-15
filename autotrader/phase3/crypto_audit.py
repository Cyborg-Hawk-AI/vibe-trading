"""Development diagnostics (spec stage A): data quality, provenance and statistical information of the crypto
snapshots. Descriptive only: no strategy is evaluated here. Output stays local (founder-only / CC BY-SA inputs).

  python -m autotrader.phase3.crypto_audit --spot SNAPDIR --foc SNAPDIR --out FILE.json
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

SPOT_SHA = "d60c81f13913f555c6c7291cf2ab34448d664d509c8dfe46374910c1bf8157d6"
FOC_SHA = "3dc36b3c3d7665cff9bfee5d0ad57c56088fe4f689a712d25f0164a298285f87"
STABLE = {"USDT", "USDC", "DAI", "USD"}


def _acf(x: np.ndarray, lag: int) -> float:
    x = x[np.isfinite(x)]
    if len(x) <= lag + 2:
        return float("nan")
    return float(np.corrcoef(x[:-lag], x[lag:])[0, 1])


def n_eff(x: np.ndarray) -> dict:
    """Effective sample size for the mean: n * var / long-run variance (EWC, the development-supported estimator)."""
    from autotrader.research_dev.phase1c5 import common
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 30:
        return {"n": n, "n_eff": None}
    nu = common.ewc_nu(n)
    lrv = float(common.ewc_lrv((x - x.mean())[None, :], nu)[0])
    return {"n": n, "n_eff": float(n * x.var(ddof=1) / lrv) if lrv > 0 else None, "ewc_nu": int(nu)}


def spot(frame: pd.DataFrame) -> dict:
    out, rets = {}, {}
    f = frame.copy()
    f["day"] = f["ts"].dt.tz_convert("UTC").dt.floor("D")
    dup = int(f.duplicated(["instrument_id", "day"]).sum())
    for sym, g in f.sort_values("day").groupby("symbol"):
        days = g["day"]
        span = int((days.iloc[-1] - days.iloc[0]).days) + 1
        gaps = days.diff().dt.days.fillna(1).astype(int) - 1
        lr = np.log(g["close"].to_numpy())
        r = np.diff(lr)
        r[(gaps.to_numpy()[1:] > 0)] = np.nan            # no return across a gap (never filled)
        rets[sym] = pd.Series(np.r_[np.nan, r], index=days.to_numpy())
        bad_ohlc = int(((g["high"] < g[["open", "close"]].max(1) - 1e-12) | (g["low"] > g[["open", "close"]].min(1) + 1e-12)).sum())
        dv = (g["volume"] * g["vwap"]).to_numpy()
        rf = r[np.isfinite(r)]
        base = sym.split("/")[0]
        rec = {"observations": int(len(g)), "first": str(days.iloc[0].date()), "last": str(days.iloc[-1].date()),
               "calendar_days_in_span": span, "missing_days_in_span": int(span - len(g)),
               "gap_count": int((gaps > 0).sum()), "longest_gap_days": int(gaps.max()),
               "ends_before_2023_12_31": bool(days.iloc[-1] < pd.Timestamp("2023-12-31", tz="UTC")),
               "ohlc_inconsistent_bars": bad_ohlc, "nonpositive_prices": int((g[["open", "high", "low", "close"]] <= 0).to_numpy().sum()),
               "zero_trade_bars_mid_quote": int((g["trades"] == 0).sum()), "zero_volume_bars": int((g["volume"] == 0).sum()),
               "median_dollar_volume_alpaca": float(np.nanmedian(dv)), "p10_dollar_volume_alpaca": float(np.nanpercentile(dv, 10)),
               "abs_log_return_gt_30pct": int((np.abs(rf) > .3).sum()), "max_abs_log_return": float(np.abs(rf).max()) if len(rf) else None,
               "ann_vol": float(rf.std(ddof=1) * math.sqrt(365)) if len(rf) > 2 else None,
               "skew": float(pd.Series(rf).skew()) if len(rf) > 3 else None,
               "excess_kurtosis": float(pd.Series(rf).kurt()) if len(rf) > 4 else None,
               "acf_returns": {k: _acf(r, k) for k in (1, 2, 5)}, "acf_abs_returns": {k: _acf(np.abs(r), k) for k in (1, 5)},
               "information": n_eff(r)}
        if base in STABLE:
            c = g["close"].to_numpy()
            rec["depeg"] = {"max_abs_deviation": float(np.max(np.abs(c - 1))), "days_abs_dev_gt_1pct": int((np.abs(c - 1) > .01).sum()),
                            "days_abs_dev_gt_0p5pct": int((np.abs(c - 1) > .005).sum())}
        out[sym] = rec
    R = pd.DataFrame(rets).sort_index()
    risky = [c for c in R.columns if c.split("/")[0] not in STABLE]
    C = R[risky].corr(min_periods=120)
    vals = C.to_numpy()[np.triu_indices(len(risky), 1)]
    core = R[risky].dropna(axis=1, thresh=900).dropna()
    pc1 = None
    if core.shape[1] >= 3 and len(core) > 100:
        ev = np.linalg.eigvalsh(np.corrcoef(core.to_numpy().T))
        pc1 = float(ev[-1] / ev.sum())
    ew = R[risky].mean(axis=1, skipna=True)
    return {"duplicates_key": dup, "per_symbol": out,
            "cross_asset": {"median_pairwise_corr": float(np.nanmedian(vals)), "p10": float(np.nanpercentile(vals, 10)),
                            "p90": float(np.nanpercentile(vals, 90)), "pc1_variance_share_complete_panel": pc1,
                            "complete_panel_assets": int(core.shape[1]), "complete_panel_days": int(len(core))},
            "equal_weight_market": {"information": n_eff(ew.to_numpy()), "acf_1": _acf(ew.to_numpy(), 1),
                                    "ann_vol": float(np.nanstd(ew) * math.sqrt(365))},
            "survivorship": "Universe is a fixed 2026 list of 24 USD pairs (hindsight selection). Pairs that ended "
                            "before 2023-12-31 are kept to their last bar; pairs never listed on Alpaca are absent."}


def oracle(frame: pd.DataFrame) -> dict:
    out = {}
    for inst, g in frame.sort_values("round_updated_at_utc").groupby("instrument_id"):
        t = g["round_updated_at_utc"]
        dt = t.diff().dt.total_seconds().dropna().to_numpy() / 60
        a = g["answer_normalized"].to_numpy()
        jump = np.abs(np.diff(np.log(a[a > 0]))) if (a > 0).sum() > 2 else np.array([])
        out[inst] = {"rounds": int(len(g)), "first": str(t.iloc[0]), "last": str(t.iloc[-1]),
                     "base": g["base_asset"].iloc[0], "quote": g["quote_asset"].iloc[0],
                     "status_not_ok": int((g["answer_status"] != "ok").sum()),
                     "duplicate_round_ids": int(g["global_round_id"].duplicated().sum()),
                     "update_interval_minutes": {"median": float(np.median(dt)), "p95": float(np.percentile(dt, 95)),
                                                 "max": float(dt.max())} if len(dt) else None,
                     "stale_over_24h_count": int((dt > 1440).sum()),
                     "answered_in_round_lag_rounds": int((g["answered_in_round"] != g["global_round_id"]).sum()),
                     "max_abs_log_jump": float(jump.max()) if len(jump) else None,
                     "information_daily": n_eff(np.diff(np.log(g.set_index("round_updated_at_utc")["answer_normalized"]
                                                               .resample("1D").last().dropna().to_numpy())))}
    return out


def dex(frame: pd.DataFrame, oracle_frame: pd.DataFrame) -> dict:
    pools, conc = {}, {}
    f = frame
    for inst, g in f.groupby("instrument_id"):
        g = g.sort_values("timestamp")
        q = g["quote_token_symbol"].iloc[0]
        pools[inst] = {"swaps": int(len(g)), "first": str(g["timestamp"].iloc[0]), "last": str(g["timestamp"].iloc[-1]),
                       "base": g["base_token_symbol"].iloc[0], "quote": q, "quote_consistent": bool(g["quote_token_symbol"].nunique() == 1),
                       "dex": f"{g['dex_protocol'].iloc[0]}_{g['dex_version'].iloc[0]}", "fee_tier": g["pool_fee_tier"].iloc[0],
                       "duplicate_tx_log": int(g.duplicated(["transaction_hash", "log_index"]).sum()),
                       "quality_not_ok": int((g["quality_flags"] != "ok").sum()),
                       "nonpositive_price": int((g["price"] <= 0).sum()),
                       "median_swap_quote": float(g["volume_quote"].abs().median()),
                       "median_tvl": float(g["pool_tvl_at_block"].median()) if g["pool_tvl_at_block"].notna().any() else None,
                       "median_slip_1k": float(g["slip_1k"].median()) if g["slip_1k"].notna().any() else None,
                       "median_slip_10k": float(g["slip_10k"].median()) if g["slip_10k"].notna().any() else None,
                       "active_days": int(g["timestamp"].dt.floor("D").nunique())}
        base = g["base_token_symbol"].iloc[0]
        conc.setdefault(base, {})[inst] = float(g["volume_quote"].abs().sum()) if q in STABLE else None
    concentration = {}
    for base, d in conc.items():
        v = {k: x for k, x in d.items() if x}
        if v:
            s = sum(v.values())
            concentration[base] = {"pools": len(d), "stable_quoted_pools": len(v), "top_pool_share": max(v.values()) / s,
                                   "hhi": float(sum((x / s) ** 2 for x in v.values()))}
    # oracle-to-DEX deviation for stable-quoted pools, as-of the latest oracle round strictly before the swap
    devs = {}
    orc = oracle_frame[oracle_frame["quote_asset"] == "USD"].sort_values("round_updated_at_utc")
    for inst, g in f[f["quote_token_symbol"].isin(["USDC", "USDT", "DAI"])].groupby("instrument_id"):
        base = g["base_token_symbol"].iloc[0].replace("WETH", "ETH").replace("WBTC", "BTC")
        o = orc[orc["base_asset"] == base][["round_updated_at_utc", "answer_normalized"]]
        if o.empty:
            continue
        g = g.sort_values("timestamp")[["timestamp", "price"]]
        m = pd.merge_asof(g, o, left_on="timestamp", right_on="round_updated_at_utc", direction="backward",
                          allow_exact_matches=False).dropna()
        if m.empty:
            continue
        bps = 1e4 * np.log(m["price"] / m["answer_normalized"])
        age = (m["timestamp"] - m["round_updated_at_utc"]).dt.total_seconds() / 60
        devs[inst] = {"matched_swaps": int(len(m)), "median_abs_bps": float(np.median(np.abs(bps))),
                      "p95_abs_bps": float(np.percentile(np.abs(bps), 95)), "share_abs_gt_100bps": float((np.abs(bps) > 100).mean()),
                      "oracle_age_minutes_median": float(age.median()), "oracle_age_minutes_p95": float(age.quantile(.95)),
                      "note": "price field orientation checked by median ratio near 1; instantaneous deviations are not "
                              "executable arbitrage (gas, impact, failure, MEV, confirmation delay not modelled here)"}
    return {"pools": pools, "pool_concentration_by_base": concentration, "oracle_to_dex_deviation": devs}


def cross_source(spot_frame: pd.DataFrame, oracle_frame: pd.DataFrame) -> dict:
    """Alpaca daily close (00:00 UTC next day) vs the latest Chainlink USD answer at that instant."""
    out = {}
    orc = oracle_frame[oracle_frame["quote_asset"] == "USD"].sort_values("round_updated_at_utc")
    s = spot_frame.copy()
    s["close_time"] = s["ts"] + pd.Timedelta(days=1)
    for sym, g in s.sort_values("close_time").groupby("symbol"):
        base = sym.split("/")[0]
        o = orc[orc["base_asset"] == base][["round_updated_at_utc", "answer_normalized"]]
        if o.empty:
            continue
        m = pd.merge_asof(g[["close_time", "close"]], o, left_on="close_time", right_on="round_updated_at_utc",
                          direction="backward").dropna()
        if len(m) < 30:
            continue
        bps = 1e4 * np.log(m["close"] / m["answer_normalized"])
        out[sym] = {"matched_days": int(len(m)), "median_bps": float(np.median(bps)),
                    "median_abs_bps": float(np.median(np.abs(bps))), "p95_abs_bps": float(np.percentile(np.abs(bps), 95)),
                    "days_abs_gt_200bps": int((np.abs(bps) > 200).sum())}
    return out


def main(argv=None) -> int:
    from autotrader.research_snapshot import load_snapshot
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spot", type=Path, required=True)
    ap.add_argument("--foc", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    sp = load_snapshot(a.spot, SPOT_SHA, "crypto/spot_bars/daily")
    orc = load_snapshot(a.foc, FOC_SHA, "crypto/oracle_prices/rounds")
    dx = load_snapshot(a.foc, FOC_SHA, "crypto/dex_swaps/events")
    doc = {"snapshots": {"spot": SPOT_SHA, "faironchain": FOC_SHA},
           "spot_daily": spot(sp), "oracle": oracle(orc), "dex": dex(dx, orc), "alpaca_vs_chainlink": cross_source(sp, orc),
           "usage_classes": {
               "crypto/spot_bars/daily": "Class A development, eligibility development_diagnostic_only, founder-only "
                                         "(Alpaca rights conditional); may enter Phase 3 stage D (P-CRYPTO); never qualification",
               "crypto/oracle_prices/rounds": "Class A/E development diagnostics; CC BY-SA 4.0 (attribution, share-alike); "
                                              "not a P-CRYPTO dataset under spec v1.0; strategy use needs Addendum 001 A5",
               "crypto/dex_swaps/events": "as oracle_prices", "derived artifacts": "most restrictive input class"}}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n")
    print(json.dumps({"spot_symbols": len(doc["spot_daily"]["per_symbol"]), "oracle_feeds": len(doc["oracle"]),
                      "dex_pools": len(doc["dex"]["pools"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
