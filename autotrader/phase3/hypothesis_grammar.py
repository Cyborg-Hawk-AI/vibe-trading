"""Phase 3 S1 automated hypothesis generation from a registered grammar (spec section 4).
Every generated configuration counts toward the family's declared search budget (multiplicity and DSR)."""
from __future__ import annotations

import hashlib
import itertools
import json

from autotrader.stats.multiplicity import family_declaration

MECHANISMS = {
    "M1": "cross-sectional momentum: under-reaction and slow information diffusion",
    "M2": "short-term reversal: liquidity provision and inventory risk premium",
    "M3": "low volatility / low beta: leverage constraints and lottery preference",
    "M4": "illiquidity premium: compensation for trading cost and liquidity risk",
    "M5": "macro-conditioned timing: time-varying risk premia",
    "M6": "crypto trend and volatility-managed exposure: volatility clustering",
    "M7": "quote-based liquidity shocks at daily or slower frequency (not latency-dependent)",
}
MIN_HOLDING_PERIODS = 1   # R1: at least one session; no intraday latency strategies


def generate(family: str, mechanism: str, grid: dict[str, list], *, horizons: list[int], universe: str,
             selection_protocol: str) -> dict:
    if mechanism not in MECHANISMS:
        raise ValueError("unregistered mechanism: add it by specification addendum, not at run time")
    if (not grid or "horizon" in grid or any(not values for values in grid.values())
            or not horizons or any(type(h) is not int or h < MIN_HOLDING_PERIODS for h in horizons)):
        raise ValueError("a family needs a non-empty grid and horizons of at least one session")
    names = sorted(grid)
    configs = [dict(zip(names, values), horizon=h)
               for values in itertools.product(*(grid[n] for n in names)) for h in horizons]
    hypotheses = []
    for i, c in enumerate(configs):
        body = {"family": family, "mechanism": mechanism, "universe": universe, "config": c}
        hid = hashlib.sha256(json.dumps(body, sort_keys=True, allow_nan=False).encode()).hexdigest()[:16]
        hypotheses.append({"id": f"{family}-{i:04d}-{hid}", **body})
    declaration = family_declaration(family, search_budget=len(configs), selection_protocol=selection_protocol,
                                     hypothesis_scope=f"{mechanism}: {MECHANISMS[mechanism]}; universe {universe}")
    digest = hashlib.sha256(json.dumps([declaration, hypotheses], sort_keys=True).encode()).hexdigest()
    return {"declaration": declaration, "hypotheses": hypotheses, "registration_digest": digest}
