# Phase 3 — Alpha Discovery Specification (canonical, v1.0)

- **Status:** registered 2026-12-15 on `research-validation-v2`.
  - Commissioned by the founder's 2026-12-15 mandate.
  - Its SHA-256 is recorded in `PHASE_2A_STATUS.json` (`phase_3_entry.spec`).
  - Amendments are numbered addenda. A registered version is never edited in place.
- **Authority:** this document defines Phase 3. It grants no expenditure, data-acquisition, licensing, paper-trading or live-trading authority.
- **Machine-checkable parts:** `autotrader/phase3/` (criteria, eligibility, grammar), tested in `autotrader/tests/test_phase3.py`.

## 1. Objective and doctrine
The objective is to find economically motivated, net-of-cost, statistically defensible return sources. Each must survive an independent untouched holdout. No claim of alpha or profit may be made before that holdout. The following are binding (Roadmap Addendum 001, R1–R5):

1. **No latency-dependent arbitrage.**
   - The minimum holding period is one trading session for equities and ETFs, and one UTC day for crypto.
   - No strategy may depend on queue position, co-location or sub-second reaction.
2. **Costs are first-class.**
   - Every reported result is net of `autotrader.economics` scenario costs, and is also reported under the 2× friction stress (`validation_ladder.stress_2x_friction`).
   - Gross results never qualify.
3. **Capital preservation.**
   - A candidate is judged on drawdown, tail and capacity as well as mean.
   - Leverage is 1× gross unless a later addendum changes it.
4. **Simple before complex.** Machine learning may enter only after simple baselines and linear models are evaluated on the same splits, and only by beating them net of costs.
5. **Market-specific qualification.**
   - Results never transfer across markets (R5).
   - Event markets, including Kalshi, futures, options and FX, are future expansion (R4). They are out of scope until their own data-licence, regulatory and estimand records exist.
6. **Integrity.**
   - No fabricated data and no imputation of missing returns.
   - No inspection of holdouts by developers.
   - Every evaluated configuration is counted, so there are no silent re-runs.
   - Founder-only data rights propagate to every derived artifact.

## 2. Entry requirements (per pathway, machine-checked by `phase3.pathways.eligibility`)
| Stage | Requirements |
|---|---|
| **D: development discovery** (stages S1–S7, labelled DEVELOPMENT) | <ul><li>This specification is registered.</li><li>Every dataset the pathway needs is acquired, verified, registered and snapshot-frozen, with observations ≥ the pathway minimum.</li><li>Every inference procedure it uses is at least development-supported (Phase 1C).</li><li>The data-use class permits the intended audience.</li></ul> |
| **H: holdout evaluation** (S8) | <ul><li>Everything for D.</li><li>An independent custodian is designated (section 12).</li><li>GATE-CUSTODY-001 is closed. This was done on 2026-12-15.</li><li>A prospective holdout is collected under custodian control.</li><li>The Phase 1C.4 and 1C.5 confirmations are signed and passed for the estimands used.</li></ul> |
| **Q: qualified claim** | <ul><li>H passed.</li><li>The independent reviewer's decision is recorded.</li></ul> |

A pathway that fails any requirement stays closed. Its gate and the reason are reported, never waived.

## 3. Pipeline
| Stage | Content | Existing implementation reused |
|---|---|---|
| S0 Registration | <ul><li>A family declaration: mechanism, universe, horizon, search budget and selection protocol.</li><li>The snapshot ID.</li><li>The registration hash, recorded before any evaluation.</li></ul> | `research_registration`, `stats.multiplicity.family_declaration`, `research_snapshot` |
| S1 Hypothesis generation | Automated enumeration from the registered grammar (section 4). Every generated hypothesis counts toward the family's search budget and its multiplicity. | `phase3.hypothesis_grammar` |
| S2 Signal construction | Point-in-time features only (section 5). | `acquisition_processing`, `dataset_manifest` |
| S3 Baselines | Cash, buy-and-hold, momentum, mean reversion and randomized exposure, plus factor attribution. | `stats.benchmarks` |
| S4 Walk-forward | <ul><li>Chronological splits.</li><li>The purge equals the label horizon, and the embargo is at least the label horizon.</li><li>Nested selection.</li><li>Net-of-cost evaluation.</li><li>A future-perturbation leakage check.</li></ul> | `stats.walkforward`, `economics` |
| S5 Multiplicity and overfitting | <ul><li>BH/BY FDR at q = 0.05, which is development-supported.</li><li>DSR with N equal to the cumulative trials in `search_history`.</li><li>CSCV PBO.</li><li>Effective trials.</li></ul> | `stats.multiplicity`, `stats.overfitting` |
| S6 Robustness | Parameter stability, stationary-bootstrap Monte Carlo, ex-ante regime analysis, capacity, alpha decay and half-life. | `phase3.robustness`, `phase3.decay`, `economics.capacity` |
| S7 Candidate registration | The criteria in section 9, evaluated fail-closed. The result is rejected or eligible for holdout. | `phase3.candidates` |
| S8 Holdout | One-shot evaluation by the custodian. Only a receipt is returned to development. | `validation_custody` |
| S9 Decision | The reviewer's qualification decision, then registration of the decision and its decay-monitoring plan. | — |

## 4. Automated hypothesis generation
Hypotheses come from a registered grammar, not from free search. A family is the product of three registered parts:
- an economic mechanism (from section 4.1);
- a signal transform with a finite parameter grid;
- a horizon set.

The family's `search_budget` is the size of that product. It is declared before evaluation.

Rules:
- **Budget.** Exceeding the budget requires a new family, and its trials count toward DSR.
- **Language models.** They may propose mechanisms only as text for human registration. They never add configurations to a live family.

### 4.1 Admissible mechanisms (v1.0)
| ID | Mechanism | Economic rationale |
|---|---|---|
| M1 | Cross-sectional momentum (12-1, 6-1, 3-1) | Under-reaction and slow diffusion of information |
| M2 | Short-term reversal (1–5 days) | Liquidity provision; inventory risk premium |
| M3 | Low volatility / low beta | Leverage constraints and lottery preference |
| M4 | Liquidity / illiquidity premium | Compensation for trading cost and liquidity risk; must survive costs |
| M5 | Macro-conditioned asset timing (term spread, inflation surprise, real activity) | Time-varying risk premia |
| M6 | Crypto trend and volatility-managed exposure | Volatility clustering; managed-exposure premia |
| M7 | Quote-based liquidity signals (bbo spread changes; daily or slower) | Liquidity shocks precede returns. Not latency-dependent. |

## 5. Signal construction
- **Point-in-time inputs.**
  - Every feature uses only information timestamped strictly before the decision time.
  - Macro releases use their release timestamp, not the reference period.
  - Joins are as-of joins.
- **Execution lag.** At least one bar between signal and execution. The default is next-session open, or the next close when only daily closes exist.
- **Survivorship.**
  - Equity universes come from all-symbol data, including later-delisted names: the Databento all-symbol `ohlcv-1d` and its definitions.
  - Current-ticker universes are refused for cross-sectional work, as Phase 2 already does.
  - Delisting returns are taken when available. Otherwise the position is closed at the last traded price, with a flagged sensitivity.
- **Corporate actions.**
  - The adjustment basis is recorded per dataset.
  - Unadjusted prices plus definitions are preferred.
  - Mixed adjustment bases are refused.
- **Missing data.** Missing values are never forward-filled across a gap longer than one bar. Missing returns are excluded, never imputed.

## 6. Baselines and models
- **Baselines.** Each candidate is compared on the same splits and the same costs against:
  - cash;
  - buy-and-hold;
  - momentum;
  - mean reversion;
  - a randomized-exposure control.
- **Factor attribution.** Required wherever factor data is licensed.
- **Model order.** Rules and linear models (`walkforward.StandardizedRidge`) come before tree or neural models.
- **Complex models.** A complex model is reported only alongside its simpler comparator, and counts as additional trials.

## 7. Backtesting and walk-forward
- **Costs and stress.**
  - Costs use the `economics` base scenario.
  - Results are also reported under the stress scenario and 2× friction.
  - Spreads and impact remain assumptions until measured (bbo-1m samples), and are labelled as assumptions.
- **Splits.**
  - Expanding or rolling windows.
  - The purge equals the label horizon, and the embargo is at least the label horizon.
  - Hyperparameters are selected only inside training windows (nested).
- **Reporting.** Net annualized Sharpe, mean, volatility, turnover, maximum drawdown, hit rate and exposure. Each gets a dependence-robust interval (EWC t, development-supported).

## 8. Multiplicity, overfitting and robustness methods
- **Multiplicity.**
  - The primary method is FDR at q = 0.05: BH under PRDS, otherwise BY.
  - FWER claims are not made: strong FWER control is not development-supported.
- **DSR.** Trials are counted from the complete search journal, with no resets.
- **PBO.** CSCV with S = 16 blocks on the aligned trial-return matrix.
- **Parameter stability.** On the registered grid, the selected point's grid neighbours must keep at least 50% of its net Sharpe (median), with the same sign in at least 80% of them.
- **Monte Carlo.**
  - A stationary bootstrap (Politis–Romano), with mean block ⌈n^{1/3}⌉ and 10,000 resamples on a registered seed.
  - It reports the Sharpe percentiles and P(max drawdown > 25%).
- **Regimes.**
  - Regimes are labelled ex ante: trailing-volatility terciles, using expanding-window cutoffs and data up to t−1 only.
  - Net mean and t are reported per regime.
- **Capacity.** `economics.capacity` at a participation of at most 5% of ADV. Capacity is reported, together with its binding constraint.
- **Alpha decay.**
  - The single-period information coefficient is computed at forward lags h = 1…H, and an exponential fit gives the half-life.
  - A trend test on rolling non-overlapping windows checks for performance decay.

## 9. Candidate registration and rejection criteria (fail-closed; `phase3.candidates.CRITERIA`)
A candidate becomes eligible for the holdout only if **every** criterion below passes. Missing evidence means "incomplete", never "pass".

| # | Criterion | Rejection rule |
|---|---|---|
| C1 | Net-of-cost performance | Net annualized Sharpe < 0.5, or gross-only evidence |
| C2 | Cost stress | Net Sharpe ≤ 0 under 2× friction |
| C3 | Multiplicity | FDR-adjusted p > 0.05 within the declared family |
| C4 | Deflated Sharpe | DSR < 0.95 |
| C5 | PBO | PBO > 0.20 |
| C6 | Parameter stability | Neighbour retention < 0.5, or sign share < 0.8 |
| C7 | Monte Carlo | 5th-percentile Sharpe ≤ 0, or P(maximum drawdown > 25%) > 0.05 |
| C8 | Regimes | Positive net mean in fewer than 2/3 of regimes, or any regime with t < −2 |
| C9 | Capacity | Capacity < $100,000 under the base scenario |
| C10 | Decay | Half-life < 2 × the rebalance interval |
| C11 | Integrity | Any holdout access, unregistered configuration, leakage-check failure, or data rights that do not permit the audience |

Rejected candidates are registered with their reasons and stay counted in the trial history.

## 10. Experiment tracking and reproducibility
Every evaluation appends one record to the registry journal:
- the registration hash;
- the snapshot ID;
- the code commit;
- the runtime fingerprint (`candidate_identity`);
- the seed;
- the configuration;
- the net metrics;
- the decision.

Records are append-only. A result is reproducible only if its snapshot, commit and seed recreate it bit-for-bit, or within the tolerance stated for the estimator.

## 11. Prioritization
A pathway's priority is its expected economic value × its statistical power at the dataset's actual coverage, divided by compute cost.
- **Power** uses `sufficiency_plan` on measured n and dependence, recomputed after acquisition.
- **Value** is the gross edge after costs at the capacity estimate.

Planned order, subject to actual coverage once data is acquired:

| Rank | Pathway | Data | Rights | Note |
|---|---|---|---|---|
| 1 | P-EQ-XS: cross-sectional daily equity factors (M1–M4) | Databento XNAS/XNYS/ARCX all-symbol ohlcv-1d 2018-05–2023, plus definitions | founder-only | About 1,400 days × thousands of names. This has the best power, and survivorship is partially remedied. |
| 2 | P-EQ-LIQ: liquidity signals (M7), measured costs | Databento bbo-1m monthly cohort samples; Alpaca bars | founder-only | Also calibrates the cost model, which every pathway needs |
| 3 | P-MACRO: macro-conditioned ETF/asset timing (M5) | Treasury, BLS, BEA, FairOnChain; Alpaca ETF bars | Free macro data is shareable; Alpaca is founder-only | Monthly n is small, so power is low; secondary |
| 4 | P-CRYPTO: crypto trend and volatility management (M6) | Alpaca crypto 2021–2023 | founder-only | About 1,000 days: insufficient for D2 at small effects, so deprioritized |
| — | Event markets (Kalshi) and latency strategies | — | — | Out of scope (R1, R4) |

## 12. Independent holdout and custodian (exact requirements)
1. **Custodian.**
   - A natural person other than the founder, Yaz, or any development agent (Claude, Codex).
   - They must have no economic interest in a specific candidate passing.
   - The founder designates them in a signed record.
2. **Separate control.** The custodian holds a host or account and credentials that no development agent can reach.
3. **Key.** The custodian generates an Ed25519 authority key, and its public key is registered. The private key never leaves the custodian.
4. **Prospective holdout.**
   - Data is collected after designation, under custodian control.
   - Observations already visible to development, including all pre-2024 data acquired in Phase 2, can never be relabelled as holdout.
5. **Protocol.**
   - Holdout evaluations run only through `validation_custody`: signed protocol, single grant, sealed holdout, receipt-only CLI.
   - Each candidate gets one evaluation, and a failure is final for that registration.
6. **Prior qualification.** The Phase 1C.4 and 1C.5 confirmations must be signed and passed for every estimand the holdout test uses.

## 13. Data rights
- Each dataset carries a use class: `founder-only`, `collaborative`, `public`.
- A derived artifact takes the most restrictive class of its inputs.
- Alpaca and Databento are `founder-only` until each provider confirms collaborative or commercial use in writing.
- Nothing derived from founder-only data is shared with Yaz or published beyond aggregate metadata.

## 14. Boundary with Yaz (Phase 2B–2I)
Phase 3 consumes the 2B–2I interfaces in `PHASE_2B_2I_INTERFACES.md`. It does not reimplement Yaz's components. Where a component is absent, Phase 3 uses the existing platform code above and records the dependency.
