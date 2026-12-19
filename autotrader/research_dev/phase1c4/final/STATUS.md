# Vibe-Trading statistical capability status — 2026-12-14

Tiers:
- **failed** — evidence against the method.
- **exploratory** — evaluated only partly, or not under a pre-registered matrix.
- **development-supported** — met pre-registered development conditions on development seeds.
- **confirmation-passed** — numerical pass of a locked, independently seeded confirmation.
- **independently qualified** — confirmation-passed, and qualification granted by the
  independent reviewer.

No capability below is confirmation-passed or independently qualified. Nothing here grants
empirical research, strategy promotion, paper trading or live trading authority.

## Mean and Sharpe inference

| Capability | Status | Evidence |
|---|---|---|
| D2 EWC t, per-period mean | **development-supported**; confirmation prepared, **not run** (authorization missing) | `PHASE_1C4_DEV_RESULTS.md`; `final/PROTOCOL.md` |
| D2 EWC t, per-period Sharpe | **development-supported**; confirmation prepared, **not run** | same |
| 1C.3 studentized stationary bootstrap (A) | failed | 1C.3 confirmation, audited raw evidence |
| B, C (bootstrap variants) | exploratory | development Stage 3 only |
| BC | failed (mean), exploratory (Sharpe) | development Stage 4 |
| D1 NW fixed-b | failed | development Stage 4 |
| F matched block bootstrap | failed (mean), exploratory (Sharpe) | development Stage 3 |
| HAC-normal, unstudentized bootstrap, cumulative Bonferroni (1C.1/1C.2) | failed (retained) | earlier phases |

## Separate claim families: not qualified by any mean or Sharpe result

Codex's separate draft qualification requirements were part of the unrecoverable commit
`9a872509`. The requirements below were written by Claude from the development evidence and the
assignment's list. Each family needs its own pre-registered matrix, an independent seed, an
independent review and its own confirmation.

| Family | Status | Minimum qualification requirements |
|---|---|---|
| Factor-adjusted alpha | exploratory (EWC / NW fixed-b near nominal in E3) | Pre-registered factor set: identity, construction, vintage, publication lag, and the tradability and cost convention. Synthetic matrix with estimated loadings, factor and residual dependence, GARCH, missing data and cost drag. Gates: size, coverage and refusal, as for the mean. Real factors only with `availability_verified = true`. |
| Multiple-testing control (independent tests) | Bonferroni/Holm exploratory; BY exploratory | FWER or FDR gates at stated K ∈ {10, 50, 200, 1000}. Mixed-null configurations: a fraction of true effects at several sizes. Simultaneous CP bounds on FWER ≤ α. Power reported. |
| Correlated strategy families | frozen Romano–Wolf **failed** under serial dependence (FWER .07–.13) | Studentized max-t with joint, dependence-preserving resampling of all strategies, using the same blocks across strategies. Calibrated under serial and cross-sectional dependence (ρ up to .9, AR, GARCH) and K up to 1000. FWER window [0, .05] by simultaneous upper bound. |
| Adaptive strategy selection (select, then test) | naive procedure **failed** (best-of-50 null passes .05 in 93%) | Testing must count the full search. Inputs: the declared search space and the number of evaluated candidates. Options are a holdout that never touches selection or a selection-adjusted procedure (e.g. max-t over the search family). Gates: FWER of the selected claim and a winner's-curse bias report. |
| Genetic-algorithm and ML search | not evaluated | Search budget declared before search. Every evaluated individual, hyperparameter set and feature variant is logged as a hypothesis. Effective-number-of-tests accounting is validated by simulation against true FWER. Nested, embargoed validation. DSR/PBO diagnostics stay diagnostics, not gates. |
| Extreme-tail marginal calibration | not evaluated | Tail p-values at the multiplicity levels in use (Bonferroni α/K down to 5e-5) need calibration of the null tail itself. Run ≥ 10⁶ null trials per cell, or importance sampling, with simultaneous bounds on the tail rejection rate at each α/K. |
| Dependence-aware mixed-null FWER | not evaluated | Matrix of mixed nulls and alternatives with cross-correlation and serial dependence. Gate: FWER ≤ .05 over every configuration with simultaneous bounds, plus power against the oracle. |
| Real-data persistence and data-sufficiency screens | not designed | A pre-registered screen deciding whether a real return series is in D2's scope. Persistence (D2 invalid at AR(.9)), effective sample size, fourth-moment adequacy for the Sharpe ratio, structural breaks. Calibrated on synthetic in-scope and out-of-scope processes for false-pass and false-refusal rates. Runs only on pre-2024 development data until a separate authority covers protected periods. |

## Phase 1C.5 development update (2026-12-14)

The table above was written before Phase 1C.5 ran. The development dispositions are in
`../../phase1c5/RESULTS.md` and the closeout in `../../PHASE_1C_CLOSEOUT.md`.

- **Development-supported:**
  - EWC_T factor alpha;
  - D2 tails at levels ≥ 2.5e-4;
  - BH (PRDS) and BY FDR control;
  - single-use holdout selection.
- **Failed:**
  - the matched-studentized moving-block max-t;
  - the eligibility screen's calibration criterion;
  - Bonferroni and Holm on D2, which failed the strict FWER rule marginally.
- **Qualified:** nothing. The governance capability registry is
  `../../phase1c5/governance.py`.

## Authorities

- Statistical qualification of D2 needs the independent reviewer's decision after the locked
  confirmation.
- Empirical research on real data, promotion, paper trading and live trading are all outside this
  phase. Each needs a separate authority that does not exist yet.
