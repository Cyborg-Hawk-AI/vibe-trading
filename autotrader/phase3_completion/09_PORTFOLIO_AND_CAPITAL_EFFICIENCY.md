# Portfolio research and capital-efficiency report

## Portfolio research (no empirical portfolio research is authorized)
Fewer than two non-rejected candidates exist, so there is nothing to combine empirically. The machinery is built
and verified on synthetic known-answer tests (`autotrader/tests/test_portfolio_capital.py`).

| Capability | Function | Known-answer test |
|---|---|---|
| Strategy and residual correlation, common-factor betas | `portfolio.correlations` | a common factor gives raw correlation > .7 and residual correlation ≈ 0 |
| Signal redundancy | `portfolio.redundancy` (\|ρ\| ≥ .7) | the redundant pair is flagged |
| Marginal and total risk contribution | `portfolio.risk_contributions` (Euler) | contributions sum to portfolio vol |
| Marginal alpha contribution | `portfolio.alpha_contributions` | linear in weights |
| Equal weight, inverse vol, diagonal risk parity, shrunk min-variance (long-only) | `portfolio.weights` | inverse-vol weights are exact |
| Walk-forward allocation, turnover costs, no-trade band | `portfolio.walk_forward` | changing future rows leaves past returns identical; the band reduces turnover; costs are charged |
| Volatility targeting (trailing, capped) | `portfolio.vol_target` | realised vol is within 5% of target |
| Drawdown control | `portfolio.drawdown_control` | goes flat after the breach for the cool-off period |

Every weighting scheme evaluated counts as one trial (`WEIGHTING_SCHEMES`, 4). Equal weight and inverse vol are
the mandatory baselines (Addendum 002 §E).

## Capital efficiency ($500 to $1,000,000; research scenarios, not allocations)
Variable costs:
- **Verified:** Alpaca crypto taker fee 0.25%; equity commission $0; SEC §31; FINRA TAF.
- **Assumed (declared ranges in `economics.ASSUMED`):** spread and square-root impact.

Fixed costs and minimum order size are **UNVERIFIED** and are shown as scenarios. No returns are projected.

| Profile | Capital | Position | Variable cost drag/yr (base) | Fixed drag @ $0 / $9 / $99 per month | Participation | Fractional needed |
|---|---:|---:|---:|---|---:|:-:|
| crypto_weekly_5_majors | $500 | $100 | 14.82% | 0.0% / 21.6% / 237.6% | 2.00e-06 | yes |
| crypto_weekly_5_majors | $1,000 | $200 | 14.92% | 0.0% / 10.8% / 118.8% | 4.00e-06 | yes |
| crypto_weekly_5_majors | $5,000 | $1,000 | 15.37% | 0.0% / 2.2% / 23.8% | 2.00e-05 | yes |
| crypto_weekly_5_majors | $10,000 | $2,000 | 15.71% | 0.0% / 1.1% / 11.9% | 4.00e-05 | yes |
| crypto_weekly_5_majors | $25,000 | $5,000 | 16.38% | 0.0% / 0.4% / 4.8% | 1.00e-04 | yes |
| crypto_weekly_5_majors | $100,000 | $20,000 | 18.20% | 0.0% / 0.1% / 1.2% | 4.00e-04 | yes |
| crypto_weekly_5_majors | $250,000 | $50,000 | 20.32% | 0.0% / 0.0% / 0.5% | 1.00e-03 | no |
| crypto_weekly_5_majors | $1,000,000 | $200,000 | 26.07% | 0.0% / 0.0% / 0.1% | 4.00e-03 | no |
| crypto_weekly_10_alts | $500 | $50 | 25.73% | 0.0% / 21.6% / 237.6% | 2.50e-04 | no |
| crypto_weekly_10_alts | $1,000 | $100 | 27.78% | 0.0% / 10.8% / 118.8% | 5.00e-04 | no |
| crypto_weekly_10_alts | $5,000 | $500 | 36.40% | 0.0% / 2.2% / 23.8% | 2.50e-03 | no |
| crypto_weekly_10_alts | $10,000 | $1,000 | 42.86% | 0.0% / 1.1% / 11.9% | 5.00e-03 | no |
| crypto_weekly_10_alts | $25,000 | $2,500 | 55.68% | 0.0% / 0.4% / 4.8% | 1.25e-02 | no |
| crypto_weekly_10_alts | $100,000 | $10,000 | 90.57% | 0.0% / 0.1% / 1.2% | 5.00e-02 | no |
| crypto_weekly_10_alts | $250,000 | $25,000 | 131.11% | 0.0% / 0.0% / 0.5% | 1.25e-01 | no |
| crypto_weekly_10_alts | $1,000,000 | $100,000 | 241.42% | 0.0% / 0.0% / 0.1% | 5.00e-01 | no |
| equity_monthly_20_large | $500 | $25 | 1.24% | 0.0% / 21.6% / 237.6% | 5.00e-08 | yes |
| equity_monthly_20_large | $1,000 | $50 | 0.76% | 0.0% / 10.8% / 118.8% | 1.00e-07 | yes |
| equity_monthly_20_large | $5,000 | $250 | 0.40% | 0.0% / 2.2% / 23.8% | 5.00e-07 | no |
| equity_monthly_20_large | $10,000 | $500 | 0.36% | 0.0% / 1.1% / 11.9% | 1.00e-06 | no |
| equity_monthly_20_large | $25,000 | $1,250 | 0.36% | 0.0% / 0.4% / 4.8% | 2.50e-06 | no |
| equity_monthly_20_large | $100,000 | $5,000 | 0.42% | 0.0% / 0.1% / 1.2% | 1.00e-05 | no |
| equity_monthly_20_large | $250,000 | $12,500 | 0.51% | 0.0% / 0.0% / 0.5% | 2.50e-05 | no |
| equity_monthly_20_large | $1,000,000 | $50,000 | 0.75% | 0.0% / 0.0% / 0.1% | 1.00e-04 | no |
| etf_monthly_5 | $500 | $100 | 0.44% | 0.0% / 21.6% / 237.6% | 5.00e-08 | yes |
| etf_monthly_5 | $1,000 | $200 | 0.32% | 0.0% / 10.8% / 118.8% | 1.00e-07 | yes |
| etf_monthly_5 | $5,000 | $1,000 | 0.24% | 0.0% / 2.2% / 23.8% | 5.00e-07 | no |
| etf_monthly_5 | $10,000 | $2,000 | 0.23% | 0.0% / 1.1% / 11.9% | 1.00e-06 | no |
| etf_monthly_5 | $25,000 | $5,000 | 0.24% | 0.0% / 0.4% / 4.8% | 2.50e-06 | no |
| etf_monthly_5 | $100,000 | $20,000 | 0.29% | 0.0% / 0.1% / 1.2% | 1.00e-05 | no |
| etf_monthly_5 | $250,000 | $50,000 | 0.34% | 0.0% / 0.0% / 0.5% | 2.50e-05 | no |
| etf_monthly_5 | $1,000,000 | $200,000 | 0.48% | 0.0% / 0.0% / 0.1% | 1.00e-04 | no |

crypto_weekly_5_majors base {500: 0.1482, 100000: 0.182, 1000000: 0.2607}
crypto_weekly_5_majors stress {500: 0.3457, 100000: 0.4472, 1000000: 0.6833}
crypto_weekly_10_alts base {500: 0.2573, 100000: 0.9057, 1000000: 2.4142}
crypto_weekly_10_alts stress {500: 1.1073, 100000: 3.7006, 1000000: 9.7347}
equity_monthly_20_large base {500: 0.0124, 100000: 0.0042, 1000000: 0.0075}
equity_monthly_20_large stress {500: 0.0725, 100000: 0.0283, 1000000: 0.0363}
etf_monthly_5 base {500: 0.0044, 100000: 0.0029, 1000000: 0.0048}
etf_monthly_5 stress {500: 0.0316, 100000: 0.0218, 1000000: 0.0267}

Minimum viable capital for a 3%/yr gross edge (base costs; fixed $0 / $99 per month):
crypto_weekly_5_majors None None
crypto_weekly_10_alts None None
equity_monthly_20_large 500 100000
etf_monthly_5 500 100000

### Reading the table
- **Crypto on Alpaca is cost-dominated.**
  - Weekly rebalancing of five majors costs about 15% a year at base (35% under stress), and the cost rises with
    size.
  - Alts cost 26% at $500 and 240% at $1M (impact on thin venue volume).
  - No crypto profile is viable for a 3% gross edge at any size.
- **Monthly equity and ETF rebalancing costs under 1.3% a year at every size.**
  - With no fixed fees, a 3% gross edge would clear costs from $500.
  - With a $99/month data fee, it clears only from $100,000. The fee plan is therefore decision-relevant for
    small accounts.
- **Scalability is separate from viability.**
  - Viability: Addendum 002 §C9a gates on minimum viable capital.
  - Scalability: §C9b reports the capacity at which net Sharpe halves (`economics.capacity`); it is not gating.
- **Fractional shares** are needed below about $3,000 for a 20-name equity book at typical prices. Fractional
  availability and minimum notional are UNVERIFIED.
