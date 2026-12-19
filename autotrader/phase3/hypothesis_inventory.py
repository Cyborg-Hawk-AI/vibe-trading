"""Phase 3 hypothesis inventory (families A-I) and a bounded, deterministic research scheduler.

Every entry is registered *before* evaluation with the mandate's fields. The scheduler only orders work; it never
runs anything whose gate is closed, never generates new configurations, and is a pure function of its inputs.
Priority = plausibility x power_at_target x executability / (1 + cpu_hours) (all inputs declared below).
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from autotrader.phase3 import qualification as Q

DATA_YEARS = {"alpaca-crypto daily": 3.0, "alpaca-crypto hourly (b2)": 3.0, "faironchain": 3.0,
              "equities daily (b2)": 8.0, "databento equities (b2)": 8.0, "macro monthly": 34.0}


def H(hid, family, name, rationale, signal, source, data, holding, execution, params, configs, benchmark, failure,
      cpu_hours, plausibility, executability, gates, duplicate_of=None, status="UNTESTED"):
    years = min(DATA_YEARS[d] for d in data)
    return {"id": hid, "family": family, "name": name, "economic_rationale": rationale, "signal": signal,
            "expected_return_source": source, "datasets": data, "holding_period": holding, "execution": execution,
            "parameter_space": params, "configurations": configs, "benchmark": benchmark,
            "statistical_requirements": {"effective_years_available": years,
                                         "mde_sharpe_at_budget": round(Q.mde_sharpe(years, max(configs, 1)), 2),
                                         "power_at_target_sharpe_1": round(Q.power_at(1.0, years, max(configs, 1)), 3)},
            "failure_modes": failure, "cpu_hours_estimate": cpu_hours, "plausibility_1_3": plausibility,
            "executability_0_1": executability, "gates": gates, "duplicate_of": duplicate_of, "status": status,
            "rejection_criteria": "spec C1-C11 (fail-closed) + BY-adjusted EWC_T (or Addendum 002 procedure) Jensen alpha "
                                  "vs the stated benchmark <= .05; any registered robustness failure rejects"}


CRYPTO = ["alpaca-crypto daily"]
GATE_CRYPTO = ["pinned qualified P-CRYPTO development snapshot (currently: incomplete, PIT unverified, power .50)"]
GATE_ADD = ["Addendum 001 approval (mechanism not in spec v1.0)"]
INVENTORY = [
    H("A1", "A", "time-series trend, vol-managed (PC-M6-001)", "slow diffusion of information and trend-following flows",
      "sign of 10-160d return / SMA / Donchian", "trend premium net of crash risk", CRYPTO, "1-7 d", "next open, Alpaca costs",
      "60-config grid", 61, "passive EW crypto", ["costs on illiquid alts", "short sample", "regime dependence"], .07, 2, .4,
      GATE_CRYPTO, status="EXPLORATORY_REJECTED"),
    H("A2", "A", "TS trend, liquidity-screened (PC-M6-002)", "as A1 restricted to tradeable assets",
      "A1 signals on assets with registered ADV floor, participation-capped sizing", "trend premium", CRYPTO, "7 d",
      "next open; participation cap 1% ADV", "12 configs (3 signals x 2 lookbacks x 2 vol)", 12, "passive EW of same universe",
      ["A1 already rejected (counts 61 prior trials)", "few assets after screen"], .02, 2, .7, GATE_CRYPTO),
    H("A3", "A", "cross-sectional relative strength (long-only top-k)", "investor under-reaction across coins",
      "rank of 30-90d return, hold top-k", "cross-sectional momentum", CRYPTO, "7 d", "long-only, no borrow",
      "lookback x k", 9, "passive EW", ["PC1 ~66% of variance: little dispersion", "survivorship"], .02, 1, .6,
      GATE_CRYPTO + GATE_ADD, duplicate_of="C2"),
    H("B1", "B", "short-horizon reversal (majors)", "liquidity provision to overreacting flows", "negative of 1-5d return",
      "liquidity premium", CRYPTO, "1-5 d", "next open", "lookback x horizon", 9, "passive BTC/ETH",
      ["ACF(1) -0.03..-0.10 below round-trip cost", "5-day reversal baseline lost ~100%"], .02, 1, .5, GATE_CRYPTO + GATE_ADD),
    H("B2", "B", "intraday reversal (hourly, >=60 min hold)", "inventory pressure at hourly horizon",
      "negative of 1-6h return", "liquidity premium", ["alpaca-crypto hourly (b2)"], "1-6 h", "next bar, 60-min minimum",
      "lookback x hold", 12, "passive", ["needs b2 acquisition", "Addendum A1 R1 conflict"], .3, 1, .4,
      ["crypto b2 acquisition", "Addendum 001 A1 decision"] + GATE_ADD),
    H("C1", "C", "pairs / cointegration, long-only legs", "common-factor mispricing reverting",
      "Engle-Granger/Johansen residual z on rolling windows", "convergence", CRYPTO, "5-30 d", "long the cheap leg only",
      "window x entry z", 16, "passive pair", ["spurious cointegration", "no shorting halves the edge", "selection bias over pairs"],
      .2, 1, .4, GATE_CRYPTO + GATE_ADD),
    H("C2", "C", "relative-value basket (long-only ranking)", "cross-sectional dispersion",
      "residual vs market factor", "idiosyncratic reversal/momentum", CRYPTO, "7 d", "long-only", "window x k", 9,
      "passive EW", ["low dispersion"], .02, 1, .5, GATE_CRYPTO + GATE_ADD),
    H("D1", "D", "oracle staleness / DEX-oracle deviation", "Chainlink deviation threshold + heartbeat create predictable lag",
      "deviation bps and oracle age", "information transmission", ["faironchain"], "minutes-hours",
      "AMM swap with gas, impact, MEV, failure, delay", "threshold x age", 12, "hold-stable",
      ["no gas/MEV/failure data: executability unverifiable", "shallow pools"], .3, 1, .1,
      ["Addendum 001 A5 + strategy-use clause for FairOnChain", "execution evidence (gas, MEV) acquisition"]),
    H("D2", "D", "stablecoin depeg reversion", "peg arbitrage by issuers", "|price-1| above threshold", "peg restoration",
      CRYPTO, "1-10 d", "Alpaca USDT/USD", "threshold", 3, "cash", ["few events (3 days >1%)", "tail default risk"], .01, 1, .5,
      GATE_CRYPTO + GATE_ADD),
    H("E1", "E", "realised-vol regime exposure", "volatility clustering; risk-managed exposure",
      "30d realised vol percentile", "vol-timing premium", CRYPTO, "7 d", "next open", "window x threshold", 8,
      "passive EW", ["overlaps A1 vol target: trials counted jointly with M6"], .02, 2, .6, GATE_CRYPTO, duplicate_of=None),
    H("F1", "F", "elastic-net over registered A-E signals", "combination of weak signals", "linear score",
      "diversified premia", CRYPTO, "7 d", "next open", "alpha x l1 ratio (nested CV)", 20, "best single baseline",
      ["~1,000 effective obs", "requires A-E baselines first"], .5, 1, .5, GATE_CRYPTO + ["A-E baselines complete"] + GATE_ADD),
    H("F2", "F", "gradient-boosted trees over registered signals", "nonlinear interactions", "GBT score", "diversified premia",
      CRYPTO, "7 d", "next open", "depth x rounds x lr (nested CV)", 27, "F1", ["overfitting", "nonstationarity"], 2.0, 1, .5,
      GATE_CRYPTO + ["F1 complete"] + GATE_ADD),
    H("G1", "G", "equity cross-sectional value/momentum/quality", "documented factor premia",
      "book-to-market, 12-1 momentum, profitability", "systematic premia", ["equities daily (b2)"], "21 d",
      "next open, Alpaca equities, borrow not assumed", "factor x quantile", 12, "SPY / FF factors",
      ["premia are risk, not alpha: must beat factor model", "needs SEC fundamentals"], 1.0, 2, .8,
      ["alpaca-stocks b2 + sec-fsds b1 acquisition", "P-EQ-XS pinned evidence"]),
    H("H1", "H", "liquidity/turnover premium (equities)", "illiquidity compensation", "Amihud illiquidity",
      "liquidity premium", ["databento equities (b2)"], "21 d", "capacity-limited", "window x quantile", 8, "SPY",
      ["capacity tiny for illiquid names"], .5, 1, .4, ["databento b2", "P-EQ-LIQ pinned evidence"]),
    H("I1", "I", "macro-conditioned allocation", "business-cycle risk premia", "yield-curve slope, unemployment change",
      "time-varying premia", ["macro monthly"], "1 m", "monthly rebalance ETFs", "indicator x threshold", 8,
      "60/40", ["few independent cycles (~5 recessions in 34y)", "publication lags (point-in-time vintages)"], .1, 2, .9,
      ["treasury b2, bls b1, bea b1 acquisition", "P-MACRO pinned evidence"]),
]


def priority(h: dict) -> float:
    if h["status"] != "UNTESTED" or h["duplicate_of"]:
        return 0.0
    return h["plausibility_1_3"] * h["statistical_requirements"]["power_at_target_sharpe_1"] * h["executability_0_1"] / (
        1 + h["cpu_hours_estimate"])


def schedule(open_gates: set[str], max_items: int = 5) -> dict:
    """Deterministic: returns runnable (all gates open) and blocked items in priority order; never more than max_items."""
    rows = sorted(INVENTORY, key=lambda h: (-priority(h), h["id"]))
    runnable = [h["id"] for h in rows if priority(h) > 0 and all(g in open_gates for g in h["gates"])][:max_items]
    blocked = {h["id"]: [g for g in h["gates"] if g not in open_gates] for h in rows
               if priority(h) > 0 and h["id"] not in runnable}
    return {"runnable": runnable, "blocked": blocked, "priority": {h["id"]: round(priority(h), 4) for h in rows}}


def checkpoint(path: Path, state: dict) -> str:
    """Append-only scheduler checkpoint; returns the record digest (resume reads the last line)."""
    body = json.dumps(state, sort_keys=True)
    d = hashlib.sha256(body.encode()).hexdigest()
    with path.open("a") as f:
        f.write(json.dumps({"sha256": d, "state": state}, sort_keys=True) + "\n")
    return d


def totals() -> dict:
    return {"hypotheses": len(INVENTORY), "registered_configurations": sum(h["configurations"] for h in INVENTORY),
            "tested_configurations": sum(h["configurations"] for h in INVENTORY if h["status"] != "UNTESTED"),
            "families": sorted({h["family"] for h in INVENTORY}),
            "max_power_at_sharpe_1": max(h["statistical_requirements"]["power_at_target_sharpe_1"] for h in INVENTORY),
            "inventory_sha256": hashlib.sha256(json.dumps(INVENTORY, sort_keys=True).encode()).hexdigest(),
            "log_note": "priority uses declared constants; scheduler cannot launch evaluations"}


if __name__ == "__main__":
    print(json.dumps({"totals": totals(), "schedule_now": schedule(set())}, indent=1))
    assert not math.isnan(sum(priority(h) for h in INVENTORY))
