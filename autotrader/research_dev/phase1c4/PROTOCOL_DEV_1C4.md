# Phase 1C.4 development protocol (pre-registration) — `1C.4-dev.1`

**Status:** development pre-registration, committed before any new candidate simulation outcome
was computed. **Not** a confirmation protocol. Nothing produced under it is qualification evidence.
Machine-readable form: `registry.py` (`registry()`, `registry_digest()`); this text and that module
must agree, and the module governs on any discrepancy.

## 0. Preserved evidence and frozen boundaries

- Phase 1C.1 (6439c19), 1C.2 (363b848), 1C.3 lock `6a0633e` (implementation `832985f`), results
  `f4e70f3`, handoff `76af6f9` and raw cells `16122d2` are not modified. `autotrader/stats/**`,
  `autotrader/phase1c3_lock.json`, `PHASE_1C_PROTOCOL_1C3.md`, `autotrader/state/phase1c3_results/**`
  and `autotrader/scripts/mc_burst.py` are read-only for this work.
- Phase 1C.3 **failed** its acceptance criteria (82 size, 251 two-sided coverage, 137 one-sided
  coverage failures; 89/360 cells pass). Those results stay as regression evidence.
- Raw 1C.3 evidence is audited read-only by `audit_1c3.py` (independent recount, independent
  Clopper–Pearson re-assessment, SHA-256 manifest, 108-trial bitwise replay spot-check). That is
  verification, not a rerun; no 1C.3 cell is regenerated.
- No AWS, paid service, protected data, historical observation, paper order or live order is used.
  Pre-2024 historical boundary and execution locks are untouched.

## 1. Corrections recorded prospectively (frozen code untouched)

1. **Rejection vs coverage.** Rejection of `H0: θ ≤ θ0` is `{L > θ0}`; one-sided coverage is
   `{L ≤ θ}`. They are complements only when `θ = θ0` (effect-0 cells). In alternative cells they
   concern different values and are not complements (in 1C.3 raw data, 5.25M alternative trials
   both reject and cover). So in effect-0 cells `size` and `coverage_one` failures are one defect
   counted twice; in alternative cells `power` and `coverage_one` are distinct endpoints.
2. **Standard-deviation divisor.** `autotrader/stats/protocol.py` (1C.2) states Sharpe with
   `ddof=1`; the locked 1C.3 influence function uses the population divisor. 1C.4 uses `ddof=0`
   for every inferential Sharpe estimate; `SR_ddof1 = SR_ddof0 · sqrt((n-1)/n)`.
3. **Protocol version.** `PROTOCOL_VERSION` in the frozen module still reads `1C.2`. 1C.4 methods
   carry their own version string (`1C.4-dev.1`) and never read the frozen constant.

## 2. Estimands and conventions

Returns `x_1..x_n`, finite, stationary, short memory. Mean `μ`; Sharpe `SR = μ/σ`, `σ` population.
Influence functions: mean `x_t − x̄`; Sharpe `z_t − SR̂ (z_t² − 1)/2`, `z_t = (x_t − x̄)/σ̂`
(general delta method; uses only a finite fourth moment, no Gaussian assumption).
Autocovariances centered, divisor `1/n`. Every candidate yields `(θ̂, se, q1, qhi, qlo)`:
two-sided 95% CI `[θ̂ − qhi·se, θ̂ − qlo·se]`; one-sided lower bound `L = θ̂ − q1·se`;
reject `H0: θ ≤ θ0` iff `L > θ0`. For bootstrap-t candidates with B = 1,999, `q1`, `qhi`, `qlo`
are the 1,900th, 1,950th and 50th ascending pivots (1C.3 conventions); `L > θ0` equals the 1C.3
p-value rule except on ties. A non-finite or non-positive scale, estimate or pivot anywhere refuses
the whole replication.

## 3. Candidates (parameters depend on n only)

| ID | Method | Parameters at n = 252 / 504 / 1000 |
|---|---|---|
| A | Frozen 1C.3 studentized stationary bootstrap (reproduced bitwise; tested) | block 14/16/20, Bartlett L 3/4/5 |
| B | Same, shorter blocks `ceil(n^(1/3))` | block 7/8/10, L 3/4/5 |
| C | Same, doubled bandwidth `2 floor(n^(1/4))` | block 14/16/20, L 6/8/10 |
| BC | Shorter blocks and doubled bandwidth | block 7/8/10, L 6/8/10 |
| D1 | Newey–West t, `S = ceil(1.3 n^(1/2))`, fixed-b critical values | S 21/30/42 (b = .083/.060/.042) |
| D2 | Equal-weighted cosine (EWC) t, `ν = floor(0.4 n^(2/3))`, Student-t(ν) critical values | ν 15/25/40 |
| F | Moving-block bootstrap-t with matched studentizers (Götze–Künsch type) | block 7/8/10 |
| Z0 | Reference only: Bartlett L = floor(n^(1/4)) HAC t, normal critical values | never carried forward |

**D1 critical values.** Simulated once (Stage 1) as the exact-n law of the Bartlett(S) t statistic
under IID N(0,1) (scale invariant), 400,000 draws per n from the registered seed; `cv1` and `cv2` are
the .90 and .95 quantiles of `|t|`. Under fixed-b asymptotics the limit law depends only on the
kernel and b, so this is the fixed-b reference distribution with its finite-n part included. The
recollected Kiefer–Vogelsang (2005) cubic approximation is reported for comparison only.

**D2 exactness.** The cosine basis `sqrt(2/n) cos(πj(t − ½)/n)`, j = 1..ν, is orthonormal and
orthogonal to the constant, so under IID Gaussian data the ν projections are IID N(0, σ²) and
independent of x̄: the t statistic is exactly Student-t(ν). Under dependence the result is the
fixed-ν (fixed-b) approximation.

**F matched studentizer.** Data world: Bartlett with L = b − 1 (weights `1 − k/b`, the overlapping
block-of-length-b variance). Bootstrap world: n/b independent moving blocks (b divides n), studentized
by the within-resample block-sum variance `n⁻¹ Σ_i (Σ_{t∈block i} (ψ*_t))²` of the centered
resampled influence series, which estimates the bootstrap-world LRV because resampled blocks are
conditionally independent. Pivots are centered at the bootstrap-population value `θ(Σ w_t δ_{x_t})`
with MBB edge weights `w_t`, not at θ̂.

**Not screened (reasons stated before screening).** Data-dependent bandwidths (Andrews 1991,
Newey–West 1994) and AR(1) prewhitening: prior review evidence shows prewhitening over-corrects
ARMA/MA cases, and data-adaptive rules add selection noise to the studentizer; double bootstrap:
×B² cost exceeds the budget. Politis–White automatic blocks: data-adaptive, deferred.

**Literature verification status.** Attempted direct reads of Lazarus–Lewis–Stock–Watson (2018),
Kiefer–Vogelsang (2005), Götze–Künsch (1996), Politis–Romano (1994) and Ledoit–Wolf (2008) failed
(publisher 403s, script-rendered pages, scanned PDF without text). A secondary source
(Casini, Deng & Perron, arXiv:2103.01604v3 §5.1) confirms the EWC estimator form and its t_B
fixed-b limit. The constants 1.3 and 0.4 and the KV polynomial remain **unverified recollections**;
the candidates are defined by the rules above regardless of their provenance, D1/D2 critical values
are derived here, and the stationary-bootstrap variance formula is derived and numerically
verified in the tests.

## 4. Data, seeds and pairing

In-scope DGPs: the ten 1C.3 processes (iid, ar_pos, ar_neg, arma_neg, arma_pos, ar2, ma_pos,
ma_neg, ar_t9, garch) with identical parameters and unit marginal variance, n ∈ {252, 504, 1000}.
Mean null 0; Sharpe nulls 0 and .5/√252; effects 0, .05, .10, .15. Vectorized generation (1,000
burn-in for Gaussian ARMA, frozen recursions for ar_t9/garch); streams differ from 1C.3.

Development seed `DEV_SEED = int(sha256('vibe-trading/phase1c4-dev/76af6f9c…')[:15], 16)`, fixed by
rule, not chosen; it is **not** an independent seed. Data for (stage, DGP, n, chunk) use
`SeedSequence([DEV_SEED, stage, dgp, n, chunk, 0])`; bootstrap family f for replication r uses
`SeedSequence([DEV_SEED, stage, dgp, n, chunk, 1, r, f])`. All candidates see identical datasets;
bootstrap families share indices across candidates (A/C, B/BC) and Sharpe shifts. Mean power at
every effect is computed from the effect-0 rows by exact location equivariance (tested).
Stage 4 uses fresh datasets (different stage code) so screening selection does not bias it.

Oracle information (DGP identity, true parameters, V_n) is used only to score outcomes.

## 5. Stages

1. **Deterministic** (`tests/`, `stage1.py`): frozen-bitwise reproduction, influence functions
   (Gâteaux check), Sharpe divisor, LRV estimators, EWC exactness, bootstrap moments and closed-form
   variance, quantile positions, rejection/coverage relation, equivariance, refusal, reproducibility,
   causal window, DGP moments, evidence safeguards; fixed-b table; studentizer-consistency analytics.
2. **Screening**: all candidates, mean N = 400 and Sharpe N = 200 shared datasets per (DGP, n),
   Sharpe at effect 0 under both nulls.
3. **Elimination** (pre-registered): a candidate is eliminated if any in-scope cell has size above
   `.06 + 3·sqrt(.06·.94/N)` or below `.04 − 3·sqrt(.04·.96/N)`, two-sided coverage outside
   `[.935 − 3s, .965 + 3s]` with `s = sqrt(.05·.95/N)`, refusals above .005, or (mean) Gaussian
   power at effects .10/.15 below `oracle − .05 − 3·sqrt(.25/N)`. Survivors are the non-eliminated
   candidates whose `D = max_cells max(|size−.05|/.01, |cov2−.95|/.015, |cov1−.95|/.015)` is within
   three paired dataset-bootstrap standard errors of the smallest D. Differences inside Monte Carlo
   uncertainty never eliminate.
4. **Precision** (priority order under the CPU ledger): non-bootstrap survivors N = 20,000 per
   (DGP, n) for mean and Sharpe effect-0 cells, and Sharpe power N = 4,000 at all effects; best
   bootstrap survivor for the mean N = 4,000; best bootstrap survivor for Sharpe N = 2,000 plus
   power N = 400 (iid, ar_pos, garch, ar_t9; n = 252, 1000); further survivors as budget allows.
5. **Stress (out of scope)**: survivors on ar_p60, ar_p90, iid_chisq4, ar_chisq4, ar_t5, iid_t3,
   garch_persist, garch_igarch at n ∈ {252, 1000}, N = 1,000, mean and Sharpe null 0. Never
   qualification evidence; failures there define scope, not candidate failure.

Metrics per cell: size/power, two- and one-sided coverage, refusals, estimator bias, mean CI width,
Monte Carlo SEs, paired differences vs A and vs the best candidate, CPU cost.

## 6. Classification

- **failed**: eliminated at Stage 3, or at Stage 4 some in-scope cell's point estimate lies outside
  an acceptance window by more than 3 Monte Carlo SEs.
- **development-supported**: every in-scope cell has point size in [.04, .06], point coverage in
  [.935, .965] (both endpoints), refusals ≤ .005; every cell's 99% Wilson interval for size meets
  [.0455, .0545] and for two-sided coverage meets [.9455, .9545] (rates a 35,000-trial simultaneous
  Clopper–Pearson confirmation can pass); mean Gaussian point power ≥ oracle − .05 at .10/.15;
  Stage 4 N achieved.
- **exploratory**: neither.
- **independently qualified**: never assigned here.

Acceptance windows, Bonferroni structure and power margins of 1C.3 are not widened.

## 7. Factor alpha (E3) and selection (E4)

Specified in `alpha.py` / `selection.py` with their own seeds (stage codes 7, 8) and run after
Stage 3. Alpha: OLS of strategy excess returns on pre-registered tradable synthetic factors with
contemporaneous timing, sandwich influence `[(X'X/n)⁻¹ x_t e_t]_0`, studentized by the surviving
non-bootstrap LRV rules (D1, D2) and Z0 as reference; planted α ∈ {0, effects}. Development only:
formal qualification needs a pre-registered factor model and a dedicated calibration matrix.

## 8. Computation

Budget 4 CPU-hours aggregate; no job starts unless ledger CPU + projected CPU ≤ 3.6 CPU-hours.
Projections use measured per-dataset costs (benchmark, locked runtime python 3.12.14 / numpy 2.2.6
/ scipy 1.18.1, single-threaded BLAS) with a 25% margin. On exhaustion the study stops, completed
chunks are kept, and the smallest remaining experiment is reported. Criteria are never changed to
fit the budget. Checkpoints are fsync'd atomic `.npz` per (stage, DGP, n, chunk).
