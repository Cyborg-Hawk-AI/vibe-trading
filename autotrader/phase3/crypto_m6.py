"""Phase 3 family PC-M6-001: crypto trend and volatility-managed exposure (spec M6) on Alpaca daily spot bars.

Registered before any outcome was computed (``registration()`` is committed and published first). Long/flat only:
no shorting or borrowing is assumed. 1x gross. Every configuration in the grid is a counted trial.

Timing (no same-bar look-ahead): the target for day t uses closes up to t-1 only, executes at the open of t (spec
default: next-session open), and earns open(t) -> open(t+1). A held asset whose next open is missing is exited at
its last traded price close(t) (spec section 5; flagged count). Returns are never forward-filled or imputed.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass

import numpy as np

from autotrader import economics

FAMILY = "PC-M6-001"
SNAPSHOT_SHA256 = "d60c81f13913f555c6c7291cf2ab34448d664d509c8dfe46374910c1bf8157d6"
STABLECOINS = ("USDT/USD", "USDC/USD")          # excluded from the universe; audited separately (depeg)
MAJORS = ("BTC/USD", "ETH/USD")
GRID = {"signal": ["tsmom", "sma", "donchian"], "lookback": [10, 20, 40, 80, 160], "vol_target": [0.0, 0.5]}
HORIZONS = [1, 7]                               # rebalance interval in days
WARMUP = 170                                     # rows before the first evaluated day (max lookback + vol window)
VOL_WINDOW, ADV_WINDOW = 30, 30
REFERENCE_AUM = 100_000.0                        # cost and capacity evaluated at the C9 scale
COST_MULTIPLIERS = (1, 2, 3, 5)
WF = {"min_train": 273, "test_size": 91, "scheme": "expanding"}   # purge = embargo = horizon
SEED = int(hashlib.sha256(b"astrid/phase3/PC-M6-001").hexdigest()[:15], 16)
MC_RESAMPLES, PBO_BLOCKS, RANDOM_CONTROLS, PERTURBATIONS = 10_000, 16, 200, 20


def configs() -> list[dict]:
    from autotrader.phase3.hypothesis_grammar import generate
    return generate(FAMILY, "M6", GRID, horizons=HORIZONS, universe="Alpaca crypto spot, 22 non-stablecoin USD pairs",
                    selection_protocol=SELECTION)["hypotheses"]


SELECTION = ("Walk-forward (expanding, min_train 273 d, test 91 d, purge = embargo = horizon): in each fold select the "
             "configuration with the highest training net Sharpe at 1x base costs; the concatenated test returns form "
             "candidate PC-M6-001-WF. Every configuration is also evaluated as its own candidate on the same test rows.")

STATUS_RULE = ("EXPLORATORY_PROMISING only if phase3.candidates.evaluate is 'eligible' (spec C1-C11, fail-closed) AND "
               "the EWC_T Jensen alpha against the gross equal-weight passive crypto portfolio has a BY-adjusted "
               "one-sided p <= 0.05 within the family; otherwise EXPLORATORY_REJECTED with every failing reason. "
               "Development data only: no status above EXPLORATORY_PROMISING is reachable in this experiment.")


def registration() -> dict:
    """The complete pre-outcome registration; its sha256 is recorded before evaluation."""
    from autotrader.research_registration import register_plan
    hyps = configs()
    reg = register_plan({
        "version": 1, "hypothesis_id": FAMILY,
        "economic_thesis": "Crypto returns show volatility clustering and slow-moving trends; long/flat trend exposure "
                           "with volatility management may earn a premium net of costs relative to passive exposure.",
        "estimand": "Mean daily net-of-cost portfolio return on walk-forward test days (open-to-open, 1x base costs)",
        "null": "Mean daily net return <= 0", "alternative": "Mean daily net return > 0",
        "meaningful_effect": 0.0005,
        "dataset_identity": f"snapshot {SNAPSHOT_SHA256} (crypto/spot_bars/daily, alpaca-crypto-2021-2023-b1)",
        "window": {"start": "2021-01-01T00:00:00Z", "end": "2024-01-01T00:00:00Z"},
        "feature_availability": "Closes up to t-1; execution at open t; Alpaca venue volume and 30-day volatility to t-1",
        "model": "Rule-based long/flat trend signals (tsmom, sma, donchian) with optional volatility targeting",
        "parameter_space": json.dumps({"grid": GRID, "horizons": HORIZONS}, sort_keys=True),
        "horizon": "Rebalance every 1 or 7 days; positions held between rebalances",
        "max_evaluations": len(hyps) + 1, "multiplicity_family": FAMILY,
        "statistical_method": "EWC t (D2, development-supported) one-sided; BY FDR over the family; DSR; CSCV PBO S=16; "
                              "stationary bootstrap; ex-ante volatility regimes; EWC_T Jensen alpha",
        "power_analysis": "MDE from measured long-run variance at the realised walk-forward test length (reported)",
        "benchmark": "cash; equal-weight passive crypto (weekly rebalanced); BTC buy-and-hold; 5-day mean-reversion "
                     "baseline; randomized-exposure controls",
        "cost_assumptions": "Alpaca crypto taker 25 bps (verified); half-spread 3 bps majors / 15 bps alts and impact "
                            "Y=1.0 sigma sqrt(q/ADV) at $100k AUM (assumed, economics base); stress 1x/2x/3x/5x",
        "validation": "development walk-forward only; no holdout access; Alpaca data founder-only",
        "invalidation": "Any look-ahead (future-perturbation check), unregistered configuration or data-rights breach",
        "qualification": "diagnostic_only"})
    body = {"family": FAMILY, "mechanism": "M6", "snapshot_sha256": SNAPSHOT_SHA256, "grid": GRID,
            "horizons": HORIZONS, "warmup": WARMUP, "walk_forward": WF, "selection_protocol": SELECTION,
            "status_rule": STATUS_RULE, "reference_aum": REFERENCE_AUM, "cost_multipliers": COST_MULTIPLIERS,
            "seed": SEED, "mc_resamples": MC_RESAMPLES, "pbo_blocks": PBO_BLOCKS, "random_controls": RANDOM_CONTROLS,
            "perturbations": PERTURBATIONS, "stablecoins_excluded": STABLECOINS,
            "hypotheses": [{"id": h["id"], "config": h["config"]} for h in hyps], "registration": reg}
    body["sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return body


# ---------------------------------------------------------------- panel
@dataclass
class Panel:
    dates: np.ndarray        # (T,) datetime64[D]
    symbols: list[str]
    open: np.ndarray         # (T, N) NaN where no bar
    close: np.ndarray
    dollar_volume: np.ndarray


def panel_from_frame(frame) -> Panel:
    f = frame[~frame["symbol"].isin(STABLECOINS)].copy()
    d = f["ts"].dt.tz_convert("UTC").dt.tz_localize(None).to_numpy().astype("datetime64[D]")
    if pd_duplicated(f["symbol"].to_numpy(), d):
        raise ValueError("duplicate (symbol, day) bars")
    dates = np.arange(d.min(), d.max() + np.timedelta64(1, "D"))
    syms = sorted(f["symbol"].unique())
    T, N = len(dates), len(syms)
    idx_d = ((d - dates[0]) // np.timedelta64(1, "D")).astype(int)
    idx_s = np.searchsorted(syms, f["symbol"].values)
    out = {}
    for col, src in (("open", f["open"]), ("close", f["close"]), ("dv", f["volume"] * f["vwap"])):
        a = np.full((T, N), np.nan)
        a[idx_d, idx_s] = src.values
        out[col] = a
    return Panel(dates, syms, out["open"], out["close"], out["dv"])


def pd_duplicated(symbols: np.ndarray, days: np.ndarray) -> bool:
    keys = np.char.add(symbols.astype(str), days.astype(str))
    return len(np.unique(keys)) != len(keys)


def _window_stat(a: np.ndarray, L: int, fn, min_count: int) -> np.ndarray:
    """fn over rows t-L..t-1 (strictly before t), NaN when fewer than min_count finite values."""
    T, N = a.shape
    out = np.full((T, N), np.nan)
    for t in range(L, T):
        w = a[t - L:t]
        ok = np.isfinite(w).sum(0) >= min_count
        if ok.any():
            with np.errstate(all="ignore"):
                out[t, ok] = fn(w[:, ok])
    return out


def features(p: Panel) -> dict:
    """Point-in-time inputs at row t (information up to t-1)."""
    logc = np.log(p.close)
    diffs = np.diff(logc, axis=0, prepend=np.nan)
    sigma = _window_stat(diffs, VOL_WINDOW, lambda w: np.nanstd(w, axis=0, ddof=1), 20) * math.sqrt(365)
    adv = _window_stat(p.dollar_volume, ADV_WINDOW, lambda w: np.nanmedian(w, axis=0), 20)
    prev_close = np.vstack([np.full((1, p.close.shape[1]), np.nan), p.close[:-1]])
    return {"sigma": sigma, "adv": adv, "prev_close": prev_close, "logc": logc}


def signal(p: Panel, kind: str, L: int, delay: int = 0) -> np.ndarray:
    """1.0 long, 0.0 flat, NaN undefined; row t uses closes up to t-1-delay."""
    c = p.close
    T, N = c.shape
    s = np.full((T, N), np.nan)
    need = int(math.ceil(0.9 * L))
    for t in range(L + 1 + delay, T):
        last = t - 1 - delay
        w = c[last - L + 1:last + 1]
        ok = np.isfinite(w).sum(0) >= need
        cur = c[last]
        if kind == "tsmom":
            ref = c[last - L]
            v = np.where(ok & np.isfinite(cur) & np.isfinite(ref), (cur > ref).astype(float), np.nan)
        elif kind == "sma":
            with np.errstate(all="ignore"):
                v = np.where(ok & np.isfinite(cur), (cur > np.nanmean(w, 0)).astype(float), np.nan)
        elif kind == "donchian":
            with np.errstate(all="ignore"):
                lo, hi = np.nanmin(w, 0), np.nanmax(w, 0)
                pos = np.where(hi > lo, (cur - lo) / (hi - lo), np.nan)
            v = np.where(ok & np.isfinite(pos), (pos > 0.5).astype(float), np.nan)
        elif kind == "long":
            v = np.where(np.isfinite(cur), 1.0, np.nan)
        elif kind == "reversal5":
            ref = c[last - 5]
            v = np.where(np.isfinite(cur) & np.isfinite(ref), (cur < ref).astype(float), np.nan)
        else:
            raise ValueError(kind)
        s[t] = v
    return s


def targets(p: Panel, feat: dict, sig: np.ndarray, vol_target: float, only: list[str] | None = None) -> np.ndarray:
    """Equal capital per eligible asset; eligible = open(t), close(t-1), signal, ADV (and sigma if targeting)."""
    elig = np.isfinite(p.open) & np.isfinite(feat["prev_close"]) & np.isfinite(sig) & (np.nan_to_num(feat["adv"]) > 0)
    if vol_target:
        elig &= np.isfinite(feat["sigma"]) & (feat["sigma"] > 0)
    if only is not None:
        elig &= np.isin(np.array(p.symbols), only)[None, :]
    n = elig.sum(1, keepdims=True)
    scale = np.ones_like(sig)
    if vol_target:
        with np.errstate(all="ignore"):
            scale = np.minimum(1.0, vol_target / feat["sigma"])
    w = np.where(elig, np.nan_to_num(sig) * scale, 0.0) / np.maximum(n, 1)
    return w


def cost_rates(p: Panel, feat: dict) -> tuple[np.ndarray, np.ndarray]:
    """Per-side fixed rate (fee + half-spread) and impact coefficient Y*sigma_daily/sqrt(ADV), economics base."""
    fee = economics.VERIFIED_FEES["ALPACA_CRYPTO_TIER1"]["taker"]
    base = economics.SCENARIOS.index("base")
    major = np.isin(np.array(p.symbols), MAJORS)
    hs = np.where(major, economics.ASSUMED["CRYPTO_MAJOR"]["half_spread_bps"][base],
                  economics.ASSUMED["CRYPTO_ALT"]["half_spread_bps"][base]) / 1e4
    Y = np.where(major, economics.ASSUMED["CRYPTO_MAJOR"]["impact_Y"][base], economics.ASSUMED["CRYPTO_ALT"]["impact_Y"][base])
    with np.errstate(all="ignore"):
        k = Y[None, :] * (feat["sigma"] / math.sqrt(365)) / np.sqrt(feat["adv"])
    return np.broadcast_to(fee + hs, p.open.shape), np.where(np.isnan(k), 0.0, k)   # +inf kept: no volume


def _impact(k: np.ndarray, q: np.ndarray) -> np.ndarray:
    """Per-side impact rate k*sqrt(q), 0 when nothing trades, capped at 100% of the traded notional (deviation D1)."""
    with np.errstate(all="ignore"):
        v = k * np.sqrt(q)
    return np.where(q > 0, np.minimum(np.nan_to_num(v, nan=1.0, posinf=1.0), 1.0), 0.0)


def simulate(p: Panel, w: np.ndarray, horizon: int, fixed: np.ndarray, k: np.ndarray, *, mult: float = 1.0,
             aum: float = REFERENCE_AUM, start: int = WARMUP) -> dict:
    """Daily portfolio returns for rows start..T-2 with drifting holdings and rebalancing every `horizon` days."""
    T, N = p.open.shape
    with np.errstate(all="ignore"):
        r_next = p.open[1:] / p.open[:-1] - 1          # row t: open t -> open t+1
        r_exit = p.close / p.open - 1                  # exit at close t when open t+1 is missing
    x = np.zeros(N)
    rows = range(start, T - 1)
    gross, net, turn, forced = [], [], [], 0
    held_w = np.zeros(N)
    for i, t in enumerate(rows):
        cost = 0.0
        traded = 0.0
        if i % horizon == 0:
            tgt = w[t]
            dx = np.abs(tgt - x)
            traded = dx.sum()
            cost = float(np.sum(dx * (fixed[t] + _impact(k[t], dx * aum)))) * mult
            x = tgt.copy()
        else:  # assets that became untradeable since the last rebalance are already exited below
            pass
        r = r_next[t].copy()
        miss = (x > 0) & ~np.isfinite(r)
        if miss.any():
            fallback = r_exit[t]
            forced += int(miss.sum())
            r[miss] = np.where(np.isfinite(fallback[miss]), fallback[miss], 0.0)
            sell = x[miss] * (1 + r[miss])
            cost += float(np.sum(sell * (fixed[t][miss] + _impact(k[t][miss], sell * aum)))) * mult
            traded += float(sell.sum())
        r = np.where(x > 0, r, 0.0)
        g = float(np.dot(x, r))
        gross.append(g)
        net.append(g - cost)
        turn.append(traded)
        held_w += x
        x = x * (1 + r) / (1 + g) if g > -1 else np.zeros(N)
        x[miss] = 0.0
    return {"gross": np.array(gross), "net": np.array(net), "turnover": np.array(turn), "forced_exits": forced,
            "avg_weight": held_w / max(len(gross), 1)}


# ---------------------------------------------------------------- metrics
def perf(r: np.ndarray, turnover: np.ndarray | None = None, periods: int = 365) -> dict:
    r = np.asarray(r, float)
    n = len(r)
    mu, sd = r.mean(), r.std(ddof=1)
    down = r[r < 0]
    eq = np.cumprod(1 + r)
    peak = np.maximum.accumulate(eq)
    dd = 1 - eq / peak
    mdd = float(dd.max()) if n else float("nan")
    # longest time from a peak to recovery of that peak (days), open if not recovered
    longest, cur = 0, 0
    for v in dd:
        cur = cur + 1 if v > 0 else 0
        longest = max(longest, cur)
    ann = (eq[-1] ** (periods / n) - 1) if n and eq[-1] > 0 else float("nan")
    wins, losses = r[r > 0], r[r < 0]
    q05 = np.quantile(r, .05)
    out = {"n": n, "mean_daily": float(mu), "ann_return_geometric": float(ann), "ann_vol": float(sd * math.sqrt(periods)),
           "sharpe": float(mu / sd * math.sqrt(periods)) if sd > 0 else 0.0,
           "sortino": float(mu / math.sqrt(np.mean(np.minimum(r, 0) ** 2)) * math.sqrt(periods)) if len(down) else float("inf"),
           "max_drawdown": mdd, "longest_drawdown_days": int(longest),
           "calmar": float(ann / mdd) if mdd > 0 and np.isfinite(ann) else float("nan"),
           "profit_factor": float(wins.sum() / -losses.sum()) if len(losses) and losses.sum() < 0 else float("inf"),
           "expected_shortfall_5": float(r[r <= q05].mean()), "win_rate": float((r > 0).mean()),
           "payoff_ratio": float(wins.mean() / -losses.mean()) if len(wins) and len(losses) else float("nan")}
    if turnover is not None:
        out["annual_turnover"] = float(np.sum(turnover) / n * periods)
    return out


def ewc_mean_test(x: np.ndarray) -> dict:
    from scipy import stats as st

    from autotrader.research_dev.phase1c5 import common
    t, nu, est, se = common.d2_t(np.asarray(x, float)[None, :], "mean")
    t, est, se = float(t[0]), float(est[0]), float(se[0])
    p = float(st.t.sf(t, nu)) if np.isfinite(t) else 1.0   # refusal never rejects
    return {"estimate": est, "se": se, "t": t, "nu": int(nu), "p_one_sided": p}


def jensen_alpha(y: np.ndarray, factors: np.ndarray) -> dict:
    """EWC_T factor alpha exactly as phase1c5.alpha.batch_alpha builds it (influence of the intercept, EWC LRV,
    t(nu)); computed alone because the module's fixed-b baseline is tabled only for the registered n."""
    from scipy import stats as st

    from autotrader.research_dev.phase1c5 import common
    y = np.asarray(y, float)
    n = len(y)
    x = np.column_stack([np.ones(n), np.asarray(factors, float).reshape(n, -1)])
    xtx = x.T @ x
    if not np.isfinite(np.linalg.cond(xtx)) or np.linalg.cond(xtx) > 1e16:
        raise ValueError("degenerate factor design")
    inv = np.linalg.inv(xtx)
    coef = inv @ x.T @ y
    e = y - x @ coef
    infl = (x @ (inv[0, :] * n)) * e
    infl = infl - infl.mean()
    nu = common.ewc_nu(n)
    se = float(math.sqrt(common.ewc_lrv(infl[None, :], nu)[0] / n))
    t = coef[0] / se
    return {"alpha_daily": float(coef[0]), "alpha_annual": float(coef[0] * 365), "se": se, "t": float(t),
            "p_one_sided": float(st.t.sf(t, nu)) if np.isfinite(t) else 1.0, "betas": [float(b) for b in coef[1:]], "nu": int(nu)}


def mde(x: np.ndarray, alpha: float = .05, power: float = .80, tests: int = 1) -> float:
    """Minimum detectable mean daily return for the EWC t (one-sided) at the realised n, Bonferroni-sized level."""
    from scipy import stats as st

    from autotrader.research_dev.phase1c5 import common
    x = np.asarray(x, float)
    n = len(x)
    nu = common.ewc_nu(n)
    lrv = float(common.ewc_lrv((x - x.mean())[None, :], nu)[0])
    return float((st.t.isf(alpha / tests, nu) + st.norm.isf(1 - power)) * math.sqrt(lrv / n))
