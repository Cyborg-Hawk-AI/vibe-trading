"""Phase 2A.0.5 transaction-cost, liquidity and capacity contract.

Verified fee facts (with source and retrieval date) are kept apart from assumptions. Spreads and impact
are ASSUMPTION ranges until measured from acquired quote/volume data; they are never reported as
measured costs. Every function fails closed when a venue, scenario or required market input is missing.
No order is ever placed; this is prospective design arithmetic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

RETRIEVED = "2026-12-14"
SCENARIOS = ("favorable", "base", "adverse", "stress")

# Verified at the source on RETRIEVED. Rates change: re-verify before any decision.
VERIFIED_FEES = {
    "SEC_SECTION_31": {"rate_per_dollar_sold": 20.60e-6, "applies": "US equity sells",
                       "source": "https://www.sec.gov/rules-regulations/fee-rate-advisories/2026-2",
                       "note": "$20.60 per million from 2026-04-04 until the FY2027 appropriation adjustment"},
    "FINRA_TAF": {"per_share_sold": 0.000166, "max_per_trade": 8.30, "applies": "US equity sells",
                  "source": "https://www.finra.org/finramanual/org/bylaws_A_1/ (Schedule A, Section 1)"},
    "ALPACA_EQUITY_COMMISSION": {"rate": 0.0, "source": "https://docs.alpaca.markets/docs/crypto-fees "
                                 "('Alpaca stock trading remains commission-free')",
                                 "note": "brokerage fee schedule PDF unreadable; CAT fee per trade not quantified"},
    "ALPACA_CRYPTO_TIER1": {"maker": 0.0015, "taker": 0.0025, "source": "https://docs.alpaca.markets/docs/crypto-fees",
                            "note": "30-day volume < $100k; fee charged in the received asset"},
    "KRAKEN_PRO_TIER1": {"maker": 0.0040, "taker": 0.0080, "source": "https://www.kraken.com/pro/fees",
                         "note": "30-day volume $0+; selected pairs -0.02%"},
}

# ASSUMPTIONS (not measured). Half-spread in basis points by scenario; square-root impact coefficient Y in
# cost = Y * sigma_daily * sqrt(order / ADV); CAT fee per trade.
ASSUMED = {
    "US_EQUITY_LARGE": {"half_spread_bps": (0.5, 1.0, 3.0, 10.0), "impact_Y": (0.5, 1.0, 1.5, 2.5)},
    "US_EQUITY_SMALL": {"half_spread_bps": (5.0, 10.0, 25.0, 75.0), "impact_Y": (0.7, 1.0, 1.5, 3.0)},
    "US_ETF_LIQUID": {"half_spread_bps": (0.3, 0.7, 2.0, 8.0), "impact_Y": (0.5, 1.0, 1.5, 2.5)},
    "CRYPTO_MAJOR": {"half_spread_bps": (1.0, 3.0, 10.0, 40.0), "impact_Y": (0.5, 1.0, 1.5, 3.0)},
    "CRYPTO_ALT": {"half_spread_bps": (5.0, 15.0, 40.0, 150.0), "impact_Y": (0.7, 1.0, 2.0, 4.0)},
}
CAT_FEE_PER_TRADE = (0.0, 0.01, 0.03, 0.05)  # assumption: unquantified pass-through
ASSUMPTION_SOURCE = ("Sensitivity ranges chosen by the implementation agent, not measured; replace with spreads and "
                     "impact estimated from acquired quotes, trades and volume (Phase 2A.0.5 follow-up).")

VENUES = {
    "ALPACA_US_EQUITY": {"asset": "equity", "fee": "ALPACA_EQUITY_COMMISSION", "regulatory": True},
    "ALPACA_CRYPTO": {"asset": "crypto", "fee": "ALPACA_CRYPTO_TIER1", "regulatory": False},
    "KRAKEN_PRO": {"asset": "crypto", "fee": "KRAKEN_PRO_TIER1", "regulatory": False},
}


class EconomicsRefusal(ValueError):
    pass


@dataclass(frozen=True)
class Trade:
    """One round trip (buy then sell) of ``notional`` dollars at ``price``."""

    venue: str
    liquidity_class: str
    notional: float
    price: float
    adv_dollars: float | None
    sigma_daily: float | None
    taker: bool = True


def _require(cond, message):
    if not cond:
        raise EconomicsRefusal(message)


def round_trip_cost(trade: Trade, scenario: str) -> dict:
    """Round-trip cost in dollars and bps, split by component. Spread counted once per side (half-spread)."""
    _require(scenario in SCENARIOS, f"unknown scenario {scenario!r}")
    _require(trade.venue in VENUES, f"no cost contract for venue {trade.venue!r}")
    _require(trade.liquidity_class in ASSUMED, f"no liquidity assumptions for {trade.liquidity_class!r}")
    _require(trade.notional > 0 and trade.price > 0, "notional and price must be positive")
    _require(trade.adv_dollars is not None and trade.adv_dollars > 0, "average daily dollar volume required")
    _require(trade.sigma_daily is not None and trade.sigma_daily > 0, "daily volatility required")
    venue = VENUES[trade.venue]
    asset_ok = trade.liquidity_class.startswith("CRYPTO") == (venue["asset"] == "crypto")
    _require(asset_ok, f"{trade.liquidity_class} does not trade on {trade.venue}")
    i = SCENARIOS.index(scenario)
    a = ASSUMED[trade.liquidity_class]
    n = trade.notional
    fee = VERIFIED_FEES[venue["fee"]]
    commission = 2 * n * (fee.get("taker" if trade.taker else "maker", fee.get("rate", 0.0)))
    spread = 2 * n * a["half_spread_bps"][i] / 1e4
    impact = 2 * n * a["impact_Y"][i] * trade.sigma_daily * math.sqrt(n / trade.adv_dollars)
    regulatory = 0.0
    if venue["regulatory"]:
        shares = n / trade.price
        regulatory = (n * VERIFIED_FEES["SEC_SECTION_31"]["rate_per_dollar_sold"]
                      + min(shares * VERIFIED_FEES["FINRA_TAF"]["per_share_sold"], VERIFIED_FEES["FINRA_TAF"]["max_per_trade"])
                      + 2 * CAT_FEE_PER_TRADE[i])
    total = commission + spread + impact + regulatory
    return {"scenario": scenario, "total_usd": total, "total_bps": 1e4 * total / n,
            "components_usd": {"commission_verified": commission, "regulatory_verified_plus_assumed_cat": regulatory,
                               "spread_assumed": spread, "impact_assumed": impact},
            "participation": n / trade.adv_dollars}


def break_even(trade: Trade, scenario: str, round_trips_per_year: float) -> dict:
    """Gross return needed to cover costs: per round trip and per year at the given turnover."""
    _require(round_trips_per_year > 0, "turnover must be positive")
    c = round_trip_cost(trade, scenario)
    per_trip = c["total_bps"] / 1e4
    return {"scenario": scenario, "break_even_return_per_round_trip": per_trip,
            "break_even_annual_return": per_trip * round_trips_per_year, "round_trips_per_year": round_trips_per_year}


def capacity(liquidity_class: str, venue: str, *, edge_bps: float, adv_dollars: float, sigma_daily: float,
             price: float, scenario: str = "base", max_cost_share: float = 0.5, max_participation: float = 0.05) -> dict:
    """Largest order (bisection) whose round-trip cost stays within ``max_cost_share`` of the gross edge, capped by a
    participation limit. Model-based sensitivity, not an empirical capacity estimate."""
    _require(edge_bps > 0, "edge must be positive")

    def cost_bps(n):
        return round_trip_cost(Trade(venue, liquidity_class, n, price, adv_dollars, sigma_daily), scenario)["total_bps"]

    budget = max_cost_share * edge_bps
    cap = max_participation * adv_dollars
    # Cost in bps is U-shaped in size: per-trade fees dominate small orders, impact dominates large ones.
    grid = [cap ** (i / 400) for i in range(401)] if cap > 1 else [cap]
    feasible = [i for i, n in enumerate(grid) if cost_bps(n) <= budget]
    if not feasible:
        return {"capacity_usd": 0.0, "binding": "costs exceed the cost budget at every size", "scenario": scenario}
    last = feasible[-1]
    if last == len(grid) - 1:
        return {"capacity_usd": cap, "binding": "participation cap", "scenario": scenario,
                "minimum_viable_usd": grid[feasible[0]]}
    lo, hi = grid[last], grid[last + 1]
    for _ in range(80):
        mid = math.sqrt(lo * hi)
        lo, hi = (mid, hi) if cost_bps(mid) <= budget else (lo, mid)
    return {"capacity_usd": lo, "binding": "impact cost", "scenario": scenario, "minimum_viable_usd": grid[feasible[0]]}


def contract() -> dict:
    """Machine-readable cost/liquidity contract for the model library (registered with each experiment)."""
    return {"version": 1, "retrieved": RETRIEVED, "scenarios": SCENARIOS, "verified_fees": VERIFIED_FEES,
            "assumed": {k: dict(v, status="assumption") for k, v in ASSUMED.items()},
            "cat_fee_per_trade_assumed": CAT_FEE_PER_TRADE, "assumption_source": ASSUMPTION_SOURCE, "venues": VENUES,
            "refusals": ["unknown venue or liquidity class", "missing ADV or volatility", "asset/venue mismatch",
                         "non-positive notional, price, turnover or edge"],
            "not_modelled": ["short borrow and locate", "margin and financing", "funding rates (no perpetuals in scope)",
                             "currency conversion (USD only)", "Alpaca CAT fee (unquantified; assumed range)"]}
