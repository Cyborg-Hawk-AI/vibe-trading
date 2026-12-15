# Phase 1C.4 — Consolidated statistical remediation: development results

**Date:** 2026-12-13/14 · **Branch:** `research-validation-v2` · **Pre-registration:** commit `87129e4`
(`PROTOCOL_DEV_1C4.md`, registry digest `1f8ef288…1d1a34`) · **Runtime:** python 3.12.14, numpy 2.2.6,
scipy 1.18.1 (the 1C.3 lock runtime), WSL2 x86_64, single-threaded BLAS, local CPU only.

**Bottom line.** One candidate, **D2: equal-weighted-cosine (EWC) t with ν = ⌊0.4 n^(2/3)⌋ and
Student-t(ν) critical values**, is **development-supported** for the mean and, separately, for the
Sharpe ratio. It met every pre-registered development condition at N = 20,000 shared datasets per
in-scope cell. Development support is not qualification. Its confirmation feasibility is marginal
in identified cells (§6), and no method here is independently qualified. Every bootstrap candidate
failed or remains exploratory, including the frozen 1C.3 method.

Evidence tiers: **[V]** verified here from repository bytes or deterministic tests · **[D]**
development simulation under the pre-registered protocol (dev seed, not independent) · **[U]**
unverified literature recollection.

---

## 1. Section A — Phase 1C.3 evidence (read-only)

The 360 raw cell files committed in `16122d2` were audited by `audit_1c3.py` [V]:

| Check | Result |
|---|---|
| Files / exact 360-cell matrix vs `phase1c3_lock.json` | 360 / exact (no missing, duplicate or extra) |
| Provenance (lock `6a0633e`, seed, protocol sha, runtime) in every file | identical |
| Trial-flag validity, counts rebuilt from raw bytes | all valid; 0 count mismatches |
| Independent re-assessment (own Clopper–Pearson by bisection, own MA(∞) oracle) | size 82, coverage_two 251, coverage_one 137, refused 0, power 0 failing; 89 cells pass |
| Agreement with stored `assessment`, `independent_assessment`, `summary.json` | 0 disagreements; failing-cell identities identical |
| Bitwise replay of 108 sampled trials (36 cells × reps 0, 17,499, 34,999) with the frozen code and seed | 108/108 identical |
| Raw-file manifest | `results/audit_1c3/raw_manifest.json`, manifest SHA-256 `1226a03b…944750` |

**Phase 1C.3 failed its acceptance criteria. That verdict is now independently reproduced from
raw evidence.** Limits: the raw files were committed by the run operator after the run, so they are
shown internally consistent and replay-consistent on sampled trials, not proven to be the unaltered
on-box output. AWS spend, instance termination and the master seed's supplier remain unverifiable
from the repository; no AWS access was used.

**Rejection vs coverage (correction of the review's statement).** In all 3,150,000 effect-0 trials,
rejection is the exact complement of one-sided coverage, so effect-0 `size` and `coverage_one`
failures are one defect counted twice. In the 9,450,000 alternative-effect trials they are *not*
complements: 5,254,071 trials both reject θ0 and cover θ. The complement relation concerns coverage
of the true null only [V].

## 2. Implemented methods (isolated in `autotrader/research_dev/phase1c4/`, frozen code untouched)

| Module | Content |
|---|---|
| `estimators.py` | plug-in mean/Sharpe (ddof = 0), influence functions, Bartlett LRV (frozen accumulation order), EWC LRV, MBB block-sum LRV, MBB population weights |
| `methods.py` | candidates A, B, C, BC, D1, D2, F, Z0; shared bootstrap indices; outcome rules |
| `dgp.py` | ten in-scope DGPs (vectorized) + eight out-of-scope stress DGPs |
| `stage1.py` | fixed-b critical values; studentizer-consistency analytics; derived stationary-bootstrap variance |
| `study.py`, `report.py` | paired, checkpointed stages; fail-closed CPU ledger; pre-registered elimination and classification |
| `alpha.py`, `integration.py` | factor-adjusted alpha (E3); Phase 2A contract adapters (no data access) |
| `selection.py` | strategy selection / multiplicity under serial dependence (E4) |
| `evidence.py`, `audit_1c3.py` | Section G safeguards; Section A audit |

## 3. Mathematical derivations

1. **Sharpe influence** (any finite 4th moment): IF(μ) = x − μ, IF(σ) = ((x − μ)² − σ²)/(2σ), so
   IF(μ/σ) = z − SR(z² − 1)/2 with z = (x − μ)/σ. Verified as a Gâteaux derivative numerically [V].
   Divisor: 1C.4 uses ddof = 0 everywhere; SR_ddof1 = SR_ddof0·√((n−1)/n). The frozen 1C.2 text
   (`ddof=1`) and `PROTOCOL_VERSION = "1C.2"` stay as written; 1C.4 code carries `1C.4-dev.1`.
2. **Stationary-bootstrap variance.** Positions t and t+h share a geometric block with probability
   q^h (q = 1 − 1/b); conditional covariance is the circular autocovariance c(h). Hence
   Var*(√n x̄*) = c(0) + 2Σ_h (1 − h/n) q^h c(h). With c(h) = C(h) + C(n − h), this is the
   Politis–Romano form C(0) + 2Σ_i [(1 − i/n)q^i + (i/n)q^(n−i)] C(i). Checked against 80,000
   resamples (within 3%) [V]. My first recollection, which applied those weights to c(h), was wrong;
   the test caught it before pre-registration.
3. **Studentizer mismatch (mechanism of the 1C.3 failure)** [D, Stage 1, 300 datasets]: the ratio
   E*[Bartlett_L(x*)] / Var*(√n x̄*) inside stationary-bootstrap resamples is 1.14 for IID at
   n = 252, 1.15 for GARCH, 1.32 for AR(−.3) and 2.05 for MA(−.55). The bootstrap-world studentizer
   overstates the bootstrap-world variance, so bootstrap pivots are too concentrated and quantiles
   too narrow. That explains the anti-conservatism even for IID data. The matched MBB studentizer
   (F) gives 0.97–0.99 everywhere, the (k − 1)/k factor of n/b blocks.
4. **EWC exactness.** The cosine basis √(2/n)cos(πj(t − ½)/n), j ≤ ν < n, is orthonormal and
   orthogonal to the constant (verified [V]). Under IID Gaussian data the ν projections are IID
   N(0, σ²) and independent of x̄, so t is exactly Student-t(ν) (KS test [V]). Under weak
   dependence the t(ν) law is the fixed-ν approximation (secondary source arXiv:2103.01604 §5.1
   confirms the estimator and its t_B limit; the 0.4 n^(2/3) rule itself is [U]).
5. **D1 fixed-b critical values**: exact-n law of the Bartlett(S) t under IID N(0,1), 400,000
   draws. Results: n = 252/504/1000 → b = .083/.060/.042, cv(one-sided) 1.8165/1.7665/1.7220,
   cv(two-sided) 2.2002/2.1320/2.0716. The recollected Kiefer–Vogelsang polynomial [U] gives
   1.829/1.776/1.737, consistent up to finite-n effects.
6. **Location equivariance** of every mean candidate (θ̂ shifts, se and pivots unchanged) is tested
   [V]. It lets mean power at every effect come exactly from the effect-0 datasets.
7. **Factor alpha**: α̂ from OLS on X_t = (1, f_t′); influence IF_t = [Q⁻¹X_t e_t]₀ (verified
   against leave-one-out deletion [V]). It equals e_t(1 − f̄′S_ff⁻¹(f_t − f̄)) to first order and so
   carries loading-estimation uncertainty. se = √(LRV(IF)/n).

## 4. Candidate comparison

### 4.1 Stage 2 screening [D] (shared datasets; mean N = 400, Sharpe N = 200 per DGP × n)

Average size / two-sided coverage over the ten in-scope DGPs:

| Cand. | Mean n=252 | Mean n=504 | Mean n=1000 | Sharpe n=252 | Sharpe n=504 | Sharpe n=1000 | Stage 3 |
|---|---|---|---|---|---|---|---|
| A (1C.3) | .0600/.932 | .0573/.940 | .0598/.940 | .0570/.930 | .0583/.935 | .0565/.942 | survives (D 4.25 / 5.0) |
| B | .0535/.946 | .0522/.945 | .0580/.948 | .0505/.943 | .0537/.940 | .0545/.948 | survives |
| C | .0575/.935 | .0563/.942 | .0598/.941 | .0527/.933 | .0575/.935 | .0563/.945 | survives |
| BC | .0537/.949 | .0515/.948 | .0575/.945 | .0500/.945 | .0532/.942 | .0550/.947 | survives (best bootstrap) |
| D1 | .0490/.952 | .0495/.954 | .0548/.949 | .0473/.951 | .0493/.946 | .0518/.950 | survives |
| D2 | .0490/.955 | .0512/.951 | .0548/.949 | .0490/.953 | .0537/.946 | .0530/.948 | survives |
| F | .0493/.955 | .0493/.949 | .0555/.949 | .0450/.954 | .0505/.944 | .0520/.950 | **eliminated (mean)**: ma_neg size .0075; survives Sharpe |
| Z0 (ref.) | .0555/.944 | .0558/.941 | .0575/.942 | .0517/.939 | .0593/.937 | .0517/.945 | eliminated (reference) |

Stage 2 reproduces the 1C.3 pattern for A (size ≈ .060, coverage ≈ .93 at n = 252).

### 4.2 Stage 4 precision [D] (fresh datasets)

| Cand. | Estimand | N / cell | Size range | Cov2 range | Mean CI width | Classification |
|---|---|---|---|---|---|---|
| **D2** | mean (30 cells) | 20,000 | .0459–.0534 | .9450–.9558 | .2172 | **development-supported** |
| **D2** | Sharpe (60 cells) | 20,000 | .0452–.0544 | .9446–.9564 | .2179 | **development-supported** |
| D1 | mean | 20,000 | .0304–.0548 | .9433–.9751 | .2158 | **failed** (ma_neg size .030/.034 at n = 252/504) |
| D1 | Sharpe | 20,000 | .0297–.0544 | .9427–.9759 | .2165 | **failed** (ma_neg) |
| BC | mean | 1,900–2,000 | .0279–.0668 | .9358–.9737 | .2081 | **failed** (ma_neg size .028; ar_t9 .067, ar2 .063 at n = 252) |
| Z0 | both | 20,000 | .0063–.0795 | .910–.996 | .2002 | reference (anti-conservative AR/ARMA, conservative ma_neg) |

Monte Carlo SE at N = 20,000: size ≈ .0015, coverage ≈ .0015. Refusals were 0 for every candidate
in every in-scope cell.

**D2 per cell, mean, size/cov2 at n = 252 · 504 · 1000** [D]:
iid .0515/.947 · .0480/.951 · .0534/.948; ar_pos .0498/.950 · .0480/.951 · .0502/.950;
ar_neg .0500/.951 · .0507/.949 · .0523/.949; arma_neg .0534/.948 · .0527/.945 · .0505/.948;
arma_pos .0521/.950 · .0507/.950 · .0515/.949; ar2 .0467/.950 · .0507/.949 · .0510/.949;
ma_pos .0491/.950 · .0485/.951 · .0498/.948; ma_neg .0464/.955 · .0459/.956 · .0488/.950;
ar_t9 .0486/.950 · .0487/.950 · .0512/.951; garch .0493/.953 · .0486/.949 · .0518/.950.

**Paired BC − D2 (same 2,000 datasets, n = 252)** [D]: size difference +.0035 to +.0132 in 9 of 10
DGPs (ar_t9 +.0132 ± .0030, garch +.0079 ± .0026), −.0137 ± .0031 for ma_neg; coverage −.010 to −.013
(ma_neg +.020). On these datasets BC's Gaussian power at effects .10/.15 exceeds D2's by ≈ .014 on
average (BC − oracle +.001, D2 − oracle −.013). That gain is the counterpart of its anti-conservatism,
not a calibrated advantage.

### 4.3 Power [D]
- **Mean, Gaussian cells, effects .10/.15:** D2 power − oracle averages −.013, worst −.040 (ar_neg,
  n = 252, e = .10: .6566 vs oracle .6970). All are inside the .05 margin at point estimates.
- **Sharpe, D2, null 0** (rejection at e = .05/.10/.15): iid n = 252 .191/.441/.729; n = 1000
  .468/.934/.999. ar_pos n = 252 .134/.298/.520; n = 1000 .313/.736/.968. garch n = 252
  .188/.442/.713. The protocol sets no Sharpe power floor.
- **Sharpe estimator bias** (D2 rows): +.0004 to +.0019 per period at n = 252, consistent with the
  known O(1/n) upward bias of the plug-in Sharpe; coverage is unaffected at these n.

### 4.4 Stress tests — OUT OF SCOPE, never qualification [D] (N = 1,000; size/cov2)

| DGP | D2 mean n=252 | D2 mean n=1000 | D2 Sharpe n=252 | D2 Sharpe n=1000 | Z0 mean n=252 |
|---|---|---|---|---|---|
| AR(.6) | .057/.947 | .039/.953 | .056/.943 | .039/.953 | .106/.869 |
| **AR(.9)** | **.120/.857** | **.068/.907** | **.108/.873** | **.069/.910** | .257/.555 |
| IID χ²(4) | .042/.954 | .049/.939 | .047/.959 | .057/.941 | .037/.955 |
| AR χ²(4) | .046/.949 | .046/.944 | .057/.942 | .052/.948 | .069/.913 |
| AR t5 | .044/.952 | .054/.946 | .046/.948 | .054/.946 | .066/.918 |
| IID t3 | .045/.952 | .041/.952 | .052/.933 | .047/.946 | .050/.944 |
| GARCH .08/.90 | .040/.955 | .052/.959 | .040/.950 | .053/.955 | .044/.950 |
| GARCH .05/.94 | .039/.959 | .049/.946 | .042/.957 | .049/.943 | .052/.952 |

D2 is invalid under strong persistence (AR(.9): effective n ≈ n/19), as fixed-ν theory predicts
when ν exceeds what the spectrum near zero supports. Scope must exclude it. Infinite-4th-moment
data (t3) degrades Sharpe coverage at n = 252, which is also out of scope.

## 5. Results by estimand

**E1 Mean.** Recommended development candidate: **D2**. All 30 in-scope cells meet the development
conditions; the 1C.3 acceptance windows and the oracle power gate are unchanged.

**E2 Sharpe.** Evaluated separately, without assuming the mean calibration transfers. D2 on the
influence series z − SR̂(z² − 1)/2 meets the conditions in all 60 cells (both nulls), including
ar_t9 and GARCH. Skewness/kurtosis stress (χ², t5) stays near nominal; t3 does not.

**E3 Factor-adjusted alpha** [D] (`alpha_summary.json`; N = 2,000; 3 tradable synthetic factors, GARCH
market; residuals IID / AR(.3) / GARCH; volatility-linked turnover costs; planted net α = 0):

| Residuals | n | EWC size/cov2 | NW fixed-b size/cov2 | HAC-normal (ref.) size/cov2 |
|---|---|---|---|---|
| IID | 252 / 1000 | .055/.946 · .048/.953 | .054/.945 · .047/.953 | .054/.939 · .050/.951 |
| AR(.3) | 252 / 1000 | .054/.945 · .045/.955 | .055/.941 · .049/.952 | **.075/.916** · .059/.941 |
| GARCH | 252 / 1000 | .051/.943 · .046/.956 | .051/.944 · .045/.958 | .052/.949 · .046/.954 |

α̂ bias ≤ .0016 (SE ≈ .0005–.001); β̂ bias ≈ 0. The sandwich influence propagates loading
uncertainty. Status: **exploratory**. Formal qualification needs a pre-registered factor model
(identity, construction, vintage, factor cost convention) and a dedicated calibration matrix.
French factors carry `availability_verified = false`, so alpha on them is diagnostic only.

**E4 Selection and multiple testing** [D] (`selection_summary.json`; n = 252, AR(.3) serial
dependence, complete null, N = 2,000; D2 p-values):

| K, ρ | Best-of-K passes .05 | Bonferroni/Holm | BY | Frozen Romano–Wolf (N = 300) | Selected annual Sharpe (null) |
|---|---|---|---|---|---|
| 10, .9 | .114 | .017 | .007 | .070 | 0.64 |
| 50, 0 | **.928** | .051 | .010 | **.133** | 2.92 |
| 50, .5 | .486 | .039 | .014 | .097 | 2.07 |
| 200, 0 | **1.000** | .058 | .010 | — | 3.45 |
| 200, .9 | .205 | .003 | .002 | — | 1.13 |

Passing an individual test after selection confers no authority: the best of 50 null strategies
"passes" 93% of the time. **The frozen Romano–Wolf procedure over-rejects under serial dependence**
(FWER .07–.13). Its 1C.2 calibration covered serially independent data only, and its bootstrap
statistic is not studentized per resample. Bonferroni/Holm on D2 p-values hold FWER near .05 (K = 200,
ρ = 0 at .058 ± .005 needs more precision in the extreme tail).

## 6. Classification of every method

| Method | Mean | Sharpe | Basis |
|---|---|---|---|
| A — frozen 1C.3 studentized stationary bootstrap | **failed** | **failed** | 1C.3 confirmation (verified raw); Stage 2 reproduction |
| B — shorter blocks | exploratory | exploratory | survived Stage 3; Stage 4 not reached (budget) |
| C — doubled bandwidth | exploratory | exploratory | survived Stage 3; Stage 4 not reached |
| BC — both | **failed** | exploratory | Stage 4 mean ma_neg size .028 (> 3 SE below .04) |
| D1 — NW fixed-b | **failed** | **failed** | Stage 4 ma_neg over-conservatism |
| **D2 — EWC t(ν)** | **development-supported** | **development-supported** | Stage 4, N = 20,000, all conditions |
| F — matched MBB bootstrap-t | **failed** | exploratory | Stage 3 mean ma_neg size .0075; Sharpe Stage 4 not reached |
| Z0 — HAC-normal reference | failed (reference) | failed (reference) | eliminated at Stage 3 |
| Alpha: EWC / NW fixed-b | exploratory | — | no pre-registered factor model or matrix |
| Romano–Wolf (frozen) under serial dependence | failed outside its calibrated scope | — | E4 |
| Bonferroni/Holm with D2 p-values | exploratory | — | E4 |
| Earlier 1C.1/1C.2 failures (HAC mean, unstudentized SB mean, HAC Sharpe, cumulative Bonferroni) | failed (retained) | failed (retained) | prior phases |

**No method is independently qualified.** That requires review, a locked protocol, an independently
supplied seed and an authorized confirmation run.

**Confirmation-feasibility caveats for D2 (do not widen windows to absorb them):**
- Plug-in probability that all effect-0 size and coverage endpoints pass a 35,000-trial simultaneous
  Clopper–Pearson confirmation, if true rates equalled the point estimates: **mean .60, Sharpe .18**.
  This is pessimistic because point estimates carry noise (SE .0015), but the ma_neg cells
  (size ≈ .045–.046) sit at the feasible boundary [.0455, .0545].
- **Power gate:** at ar_neg, n = 252, e = .10 the point margin is −.040. The projected 35,000-trial
  simultaneous lower bound lands ≈ .001 below oracle − .05, so that endpoint would fail about half
  the time. The cost comes from t(15) critical values at n = 252.
- These are reasons for the reviewer to decide prospectively: accept the risk, or commission a new
  development candidate (for example a different ν rule) under a new pre-registration. Do not tune D2
  on these observed cells.

## 7. Remaining deficiencies and qualification blockers

1. No confirmation run; D2 is development-supported only (dev seed, not independent).
2. D2 confirmation risk at ma_neg size/coverage and ar_neg power at n = 252 (§6).
3. Bootstrap candidates B, C (mean, Sharpe) and BC, F (Sharpe) unresolved at Stage 4 precision.
   Remaining projected cost about 16 CPU-hours (ledger stop report). They are not needed for the D2
   path.
4. Scope: D2 fails under strong persistence (AR(.9)). The confirmation scope must exclude it, and a
   data-sufficiency/persistence screen is needed before any real-data use.
5. Alpha: no pre-registered factor model, cost convention or calibration matrix.
6. Selection: the frozen Romano–Wolf needs a studentized, dependence-calibrated replacement. Search
   budgets for genetic optimization, ML and parameter search must count the effective number of
   distinct hypotheses explored, declared before search, including every evaluated individual,
   hyperparameter and feature variant. Correlated families need joint-resampling max-t calibrated
   under serial dependence. The DSR/PBO diagnostics stay diagnostics.
7. Raw 1C.3 provenance limits (§1); AWS spend and termination are unverified.
8. No independent trust root or research authority is provisioned.
9. Literature: primary texts of LLSW 2018, Kiefer–Vogelsang 2005, Götze–Künsch 1996,
   Politis–Romano 1994 and Ledoit–Wolf 2008 could not be read (403s, script-rendered pages, scanned
   PDF). Results here rest on derivations and simulations, not on those texts.

## 8. Measured computation

| Item | CPU |
|---|---|
| Ledger total (stage 1, stage 2, stage 4, stage 5, alpha, selection) | **3.602 CPU-h** (stop threshold 3.6 h reached; new jobs refused) |
| Outside the ledger: audit, benchmarks, profiling, tests, analysis/report scripts | ≈ 0.15–0.2 CPU-h (measured: audit 8 s, tests ≈ 140 s, analysis ≈ 320 s; other items under a minute each) |
| **Aggregate** | **≈ 3.8 CPU-h, under the 4 CPU-hour cap**; no AWS, paid service or spend |
| Peak RSS | ≈ 270 MiB per worker |
| Storage | 1,243 raw checkpoints, 144 MB compressed. Committed: stage 2, stage 4 BC bootstrap, stage 5, alpha (≈ 17 MB). Retained outside git (deterministically regenerable, ≈ 0.4 CPU-h): `stage4_nb/`, `stage4_nb_sharpe_power/` (128 MB). `results/raw_manifest.json` (manifest SHA-256 `584edd15…79fb4e`) hashes every raw file, committed or not. Per-cell statistical summaries for all candidates: `results/report.json`. |

Throughput (5 workers on 6 physical cores): bootstrap families ≈ .09 s per dataset (BC, mean,
averaged over n); non-bootstrap D1 + D2 + Z0 ≈ 2 ms per dataset for mean plus two Sharpe nulls.
Ten workers on hyperthreads and repeated table reads first cost about 3× CPU per job (deviation 1).

**Projected confirmation cost for D2** (1C.3-sized matrix, 360 cells × 35,000 = 12.6M trials): about
12.6M × 0.5–2 ms ≈ **2–7 CPU-hours locally**, dominated by data generation. The frozen per-observation
DGP loop would be slower, so benchmark the locked generator before any authorization. The 1C.3
bootstrap needed about 103 CPU-hours.

## 9. Tests and reproducibility

```bash
# environment (exact 1C.3 lock runtime)
uv venv -p 3.12.14 ~/venvs/vt1c4lock && uv pip install -p ~/venvs/vt1c4lock/bin/python \
    -r autotrader/requirements.txt numpy==2.2.6 scipy==1.18.1
export PYTHONPATH=$PWD OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m pytest autotrader/research_dev/phase1c4/tests autotrader/tests/test_stats_studentized.py \
    autotrader/tests/test_stats_confirmation_1c3.py autotrader/tests/test_stats_multiplicity.py \
    autotrader/tests/test_stats_returns.py autotrader/tests/test_frozen_identity.py \
    autotrader/tests/test_stats_inference.py -q                       # 105 passed
python -m autotrader.research_dev.phase1c4.audit_1c3                  # Section A audit
python -m autotrader.research_dev.phase1c4.study stage1|stage2|stage3|stage4|stage5 '["D1","D2","Z0"]'|report
python -m autotrader.research_dev.phase1c4.alpha
python -m autotrader.research_dev.phase1c4.selection
```

Seeds derive only from `DEV_SEED` (rule in `registry.py`) and stage, DGP, n, chunk and replication
indices. Re-running a stage skips existing checkpoints; deleting one reproduces it bit-for-bit.
Deviations: `results/deviations.json` (three entries, none statistical).

## 10. Next assignment (exact)

> **Update 2026-12-14:** the confirmation package is implemented, tested and benchmarked in `final/` (reconstruction, implementation commit `67757ca`). What remains is the signed authorization sequence in `final/APPROVAL_PACKAGE.md`.

See `PHASE_1C4_CONFIRMATION_PROTOCOL_DRAFT.md`. The independent reviewer should:
1. review this development evidence and the draft;
2. decide prospectively on the §6 feasibility risks; any method change is a new development cycle;
3. freeze the protocol and lock;
4. publish a seed commitment, then supply the seed after the lock;
5. authorize the computation and its budget explicitly.
Until then nothing is launched.
