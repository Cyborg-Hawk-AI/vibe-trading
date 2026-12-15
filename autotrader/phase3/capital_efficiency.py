"""Capital-efficiency scenarios ($500 to $1M). Research arithmetic only: no orders, no brokerage access.

Variable costs come from economics.round_trip_cost (verified fees + declared spread/impact assumptions).
UNVERIFIED inputs are explicit parameters and are reported as such; nothing is projected as a return.
"""
from __future__ import annotations

from autotrader import economics as E

CAPITAL = (500, 1_000, 5_000, 10_000, 25_000, 100_000, 250_000, 1_000_000)
UNVERIFIED = {
    "min_order_usd": {"value": 1.0, "status": "UNVERIFIED: confirm Alpaca minimum notional for fractional equity and crypto orders"},
    "fixed_monthly_usd": {"scenarios": (0.0, 9.0, 99.0),
                          "status": "UNVERIFIED: live market-data/platform fees; 0 = free feed, 99 = premium feed assumption"},
}
PROFILES = {
    "crypto_weekly_5_majors": {"venue": "ALPACA_CRYPTO", "cls": "CRYPTO_MAJOR", "positions": 5, "round_trips_per_year": 26,
                               "adv": 50e6, "sigma": .035, "price": 30_000},
    "crypto_weekly_10_alts": {"venue": "ALPACA_CRYPTO", "cls": "CRYPTO_ALT", "positions": 10, "round_trips_per_year": 26,
                              "adv": 200e3, "sigma": .06, "price": 10},
    "equity_monthly_20_large": {"venue": "ALPACA_US_EQUITY", "cls": "US_EQUITY_LARGE", "positions": 20,
                                "round_trips_per_year": 12, "adv": 500e6, "sigma": .02, "price": 150},
    "etf_monthly_5": {"venue": "ALPACA_US_EQUITY", "cls": "US_ETF_LIQUID", "positions": 5, "round_trips_per_year": 12,
                      "adv": 2e9, "sigma": .012, "price": 400},
}


def scenario(profile: str, capital: float, cost_scenario: str = "base", fixed_monthly: float = 0.0) -> dict:
    p = PROFILES[profile]
    notional = capital / p["positions"]
    if notional < UNVERIFIED["min_order_usd"]["value"]:
        return {"profile": profile, "capital": capital, "feasible": False, "reason": "position below minimum order"}
    c = E.round_trip_cost(E.Trade(p["venue"], p["cls"], notional, p["price"], p["adv"], p["sigma"]), cost_scenario)
    variable = c["total_bps"] / 1e4 * p["round_trips_per_year"]
    fixed = 12 * fixed_monthly / capital
    whole_shares = notional >= p["price"]
    return {"profile": profile, "capital": capital, "feasible": True, "position_usd": notional,
            "variable_cost_drag_annual": variable, "fixed_cost_drag_annual": fixed,
            "total_cost_drag_annual": variable + fixed, "participation_per_trade": c["participation"],
            "components_bps": {k: 1e4 * v / notional for k, v in c["components_usd"].items()},
            "requires_fractional": not whole_shares, "cost_scenario": cost_scenario}


def table(cost_scenario: str = "base") -> list[dict]:
    rows = []
    for prof in PROFILES:
        for cap in CAPITAL:
            for fm in UNVERIFIED["fixed_monthly_usd"]["scenarios"]:
                rows.append(scenario(prof, cap, cost_scenario, fm))
    return rows


def minimum_viable_capital(profile: str, gross_edge_annual: float, cost_scenario: str = "base",
                           fixed_monthly: float = 0.0) -> float | None:
    """Smallest CAPITAL level at which the stated gross edge exceeds total cost drag (None if none)."""
    for cap in CAPITAL:
        s = scenario(profile, cap, cost_scenario, fixed_monthly)
        if s["feasible"] and gross_edge_annual > s["total_cost_drag_annual"]:
            return cap
    return None
