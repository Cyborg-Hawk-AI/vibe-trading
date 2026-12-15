# Phase 3 Specification — Addendum 001 (DRAFT for founder review; not in effect)

- **Amends:** `PHASE_3_ALPHA_DISCOVERY_SPEC.md` v1.0, sha256 `b5d1d659…a99c`, without editing it.
- **Drafted:** 2026-12-15, at the founder's request.
- **Takes effect** only when the founder approves it in writing. Its SHA-256 is then recorded in
  `PHASE_2A_STATUS.json` under `phase_3_entry.addenda`. Until then, v1.0 governs unchanged.
- **Written blind.** No Phase 3 strategy, signal or candidate has been evaluated on any data:
  - the candidate registry is empty;
  - no acquired dataset is registered at drafting time.

  Nothing below was chosen with knowledge of empirical performance. Every threshold is fixed here
  and may not be revised after results are seen except by a later numbered addendum. That
  addendum must disclose which results its author had seen.

## A1. Intraday, non-latency research (5-minute to 1-hour horizons)

### A1.1 Conflict to resolve first (founder decision)

Two binding rules conflict with 5-minute holding periods:
- Spec §1.1 sets the minimum holding period at one session for equities and one UTC day for
  crypto.
- Roadmap Addendum 001 R1 requires "registered holding periods of hours or longer".

This addendum cannot override R1. The founder chooses one option:

| Option | Signal and bar resolution | Minimum holding period | Requires |
|---|---|---|---|
| **A (recommended)** | 5-minute to 1-hour bars | **60 minutes** | Amending only spec §1.1. Consistent with R1. |
| B | 5-minute to 1-hour bars | 5 minutes | Also amending R1 by a new roadmap addendum |

Option A captures intraday information, such as order-flow imbalance at the open or macro-release
drift, without a holding period shorter than R1 permits. Option B multiplies turnover by up to
12× and makes execution and cost-model error the dominant risk.

### A1.2 Rules for any intraday candidate (both options)

1. **Not latency-dependent.**
   - Signals use only completed bars.
   - Orders are assumed to execute no earlier than the open of the bar after the signal bar, plus
     the registered delay.
   - The test fails the candidate if its edge disappears when execution is delayed by one
     additional bar (new criterion C12).
   - No dependence on queue position, co-location, sub-second data or order-book events finer
     than the bar.
2. **Execution feasibility** must be shown before registration:
   - costs from **measured** quotes at the same resolution (Databento bbo-1m or Alpaca quotes),
     not assumed spreads;
   - market impact at ≤ 1% of the bar's traded volume per order;
   - every trade at ≥ 2 × the measured half-spread inside the bar is tested under the 2× friction
     stress;
   - excluded windows: the first and last 5 minutes of the session, halts and auctions, unless a
     separately registered mechanism needs them.
3. **Estimand and statistics.**
   - The tested series is the candidate's **daily** net-of-cost P&L, aggregated from intraday
     trades, with flat overnight positions unless registered otherwise.
   - The D2 qualification therefore applies at daily n, in its qualified scope. No new
     intraday-return estimand is introduced.
   - Intraday-level results are diagnostics only.
4. **Data.**
   - Today the proposals hold 1-hour bars: Alpaca stocks 2016–2023 and crypto 2021–2023.
   - 5-minute bars need a new acquisition batch: Alpaca, at $0 under the existing authorization.
     It follows the usual signed-proposal and approval flow.
   - Measured intraday costs need the Databento bbo-1m samples.
   - No intraday candidate can register until both exist.
5. **Mechanisms.** Add M8, an intraday mechanism with an economic rationale: for example,
   scheduled-release drift, opening-imbalance reversal or intraday momentum into the close. It is
   subject to §4.1 admissibility and the hypothesis-grammar count.
6. **Multiplicity.** Every bar resolution × holding period × signal tried counts toward the
   family. There is no free choice of resolution after the fact.

## A2. Minimum viable deployment capacity (separate from the $100,000 scalability threshold)

v1.0 criterion C9 rejects a candidate whose capacity is below $100,000. This addendum splits C9
into two parts:

| ID | Name | Rule | Effect |
|---|---|---|---|
| C9a | Minimum viable deployment capacity (MVDC) | Capacity ≥ **MVDC** under the base cost scenario, at ≤ 5% ADV (daily) or ≤ 1% of bar volume (intraday) | **Gating** for registration and holdout |
| C9b | Scalability | Capacity ≥ $100,000 under the base scenario | **Not gating** for registration. Recorded as `scalable: true/false`. Gating for any future deployment above MVDC. |

**MVDC value: founder decision, fixed now.**
- Proposed default: **$10,000**, roughly the smallest account at which fixed per-trade costs and
  minimum order sizes stay below 10% of the expected edge.
- It must be set before any candidate is evaluated, and it cannot be lowered for a specific
  candidate.

Approval of this addendum authorizes no deployment, paper trading or live trading.

## A3. Crypto priority from measured coverage and power

The v1.0 §11 table ranks P-CRYPTO 4th by assumption: "about 1,000 days: insufficient". This
addendum replaces every **planned rank** with a mechanical rule, applied once all registered
datasets have passed sufficiency assessment and before any pathway's results are inspected:

1. **Coverage.** For each pathway, compute:
   - n, the number of usable daily observations of the tested P&L series, from the registered
     manifests;
   - the cross-sectional breadth N.
2. **Power.** Compute `sufficiency_plan` with the measured dependence. It gives the minimum
   detectable daily effect for the pathway's D2 estimand at α = .05 one-sided and power .80.
3. **Admission.** A pathway is admitted if its n is inside the qualified D2 scope (252, 504 or
   1,000 days). It is ranked by:

   `rank score = economic prior (fixed now) / MDE`

   The economic priors are fixed now:

   | Pathway | Economic prior |
   |---|---|
   | P-EQ-XS | 1.0 |
   | P-EQ-LIQ | 0.8 |
   | P-CRYPTO | 0.8 |
   | P-MACRO | 0.6 |
   | P-INTRADAY (if A1 is adopted) | 0.6 |

4. **Crypto specifics.**
   - Crypto trades every UTC day, so 2021–2023 gives n ≈ 1,095.
   - With continued Alpaca collection (free), n reaches the 1,000-day D2 cell without assumption.
   - Cross-sectional crypto designs (N ≈ 20 coins) are ranked on the pooled estimator's MDE.
5. **Recording.** The ranking is computed by `phase3.pathways` and recorded with its inputs. Ties
   and pathways ranked below a data gap are reported, not dropped.

## A5. Crypto hypothesis families beyond M6 (proposed; every family UNTESTED until this addendum is approved)

Spec v1.0 admits only mechanism M6 on P-CRYPTO. The families below are proposals. Nothing in them may be evaluated
before the founder approves this clause. Each family must also register a configuration count before evaluation.

Every family must register the following, as M6 family PC-M6-001 did:
- economic rationale;
- signal;
- data;
- holding period;
- execution assumptions;
- full parameter space and configuration count;
- expected failure modes;
- rejection criteria.

Shared rules:
- long/flat only;
- 1× gross;
- next-bar execution;
- costs are the PC-M6-001 schedule (taker fee, half-spread and square-root impact), with stress at 1×, 2×, 3× and 5×;
- delisting is a forced exit at the last close.

The criteria are spec C1–C11 plus the Jensen-alpha rule against passive equal-weight crypto.

| Family | Mechanism (proposed) | Data | Max configs | Main failure modes known from the audit |
|---|---|---|---|---|
| B mean reversion | M2-crypto: 1–5-day reversal on liquid majors | alpaca-crypto daily, hourly b2 once acquired | 24 | Daily return ACF(1) is about −0.03 to −0.10, smaller than the round-trip cost of about 56 bps on alts; the edge would be cost-dominated |
| C relative value | M1-crypto: long-only cross-sectional momentum or ranking (no shorts, no borrow) | alpaca-crypto daily | 24 | PC1 explains about 66% of variance, so dispersion is small; there are only 11 to 20 assets at a time; the universe is hindsight-selected |
| D DEX/oracle | M7 (new): Chainlink-vs-DEX deviation and oracle-staleness signals | FairOnChain b1 (CC BY-SA), diagnostic class | 12 | Median deviation is 36–114 bps with median oracle age around 20 min; stable-pool TVL is $6k–$1.1M; quality flags are on 18–100% of swaps; gas, MEV, failed transactions and confirmation delay are not in the data. Only UNI/USDC has enough depth. This family is the most likely to be non-executable |
| E volatility and regime | M6 extension: realised-vol regime exposure | alpaca-crypto daily | 16 | It overlaps PC-M6-001 (vol target); trials must be counted jointly with M6 |
| F ML | Only after B–E baselines exist; feature set limited to registered B–E signals | as B–E | registered per model | Overfitting given about 1,000 effective daily observations |

An addendum is also needed for any strategy use of the FairOnChain data. Until then it stays DEVELOPMENT_DIAGNOSTIC_ONLY.

## A4. Unchanged

All other v1.0 clauses are unchanged, including:
- C1–C8, C10 and C11;
- the custodian requirements;
- data rights;
- founder-only restrictions;
- the no-latency doctrine as amended above;
- 1× gross leverage.
