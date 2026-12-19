# Master Roadmap Addendum 001: future market expansion requirements

Recorded 2026-12-14. These are **future architectural requirements**; none is implemented in Phase 2. No new
market, venue, broker, data provider or credential is added by this record.

| ID | Requirement | Binding implication |
|---|---|---|
| R1 | Lower-frequency systematic strategies, not latency arbitrage | Registered holding periods of hours or longer. Infrastructure is not built to compete on latency. |
| R2 | Realistic spreads, slippage, fees, market impact and liquidity constraints | Every evaluation uses `autotrader.economics` scenarios. Measured spreads and impact replace assumptions before any profitability claim. Gross results never qualify. |
| R3 | Cloud execution resilience and independent risk controls | Execution must be separable from research. A risk process independent of the strategy can veto and flatten. Failover is tested before any deployment authority. |
| R4 | Expansion to equities, futures, options, FX, fixed income and event markets, including Kalshi sports contracts | Each market gets its own instrument identity namespace, calendar, settlement and margin model, and data-licence record. Event contracts are bounded-payoff binary instruments, not returns-on-price series. |
| R5 | Market-specific statistical, regulatory and execution qualification | Qualification never transfers across markets. Each needs its own estimand and dependence scope, a regulatory review (e.g. CFTC-regulated event contracts, futures and options suitability) and an execution-quality validation. |

## Preconditions before any expansion phase
1. Phase 1C qualification is complete for the estimands the market would use.
2. Phase 2A data foundation is acquired and audited, and GATE-CUSTODY-001 is resolved.
3. A founder decision with a market-specific budget, licence review and regulatory review.

The machine-readable copy is in `PHASE_2A_STATUS.json` under `roadmap_addendum_001`.
