# Statistical inference calibration report (IC-1, IC-2)

Everything here is synthetic. No market data was used, and no estimator was chosen by its effect on any empirical
result.

## 1. Codex finding (reproduced)
| Scenario (n = 252) | EWC_T size | EWC_T 95% coverage |
|---|---:|---:|
| AR(1) ρ = .85 | 8.13% | 91.33% |
| AR(1) ρ = .95 | 16.58% | 75.12% |

The reproduction from the delivered script gives identical counts; the largest float difference is 1e-18.

## 2. IC-1 (design published at `260f1ef` before any simulation)

### Design
- **Data-generating processes (18):** iid; AR(1) ρ ∈ {.3, .6, .85, .95, .99, −.3, −.6}; GARCH; t3; GARCH-t5;
  overlapping 5-day and 20-day returns; 30% stale prices; irregular 1–3-day spacing; a variance break; Markov
  volatility regimes; a beta break.
- **Sample sizes:** n ∈ {252, 637, 1,095}, with 10,000 replications per cell.
- **Estimators (12):** OLS_IID, NW_N, NW_A, PW_NW, EWC_T, EWC_Q12, CBB, SUBSAMPLE, and gated variants that
  refuse when the lag-1 autocorrelation of the alpha influence series exceeds .5 or .7.
- **Verdict windows (pre-declared, the same as 1C.5):** size [4%, 6%] and coverage [93.5%, 96.5%], judged from
  99% Clopper–Pearson intervals.
- Cell results: `research_dev/inference_calibration/results/IC-1-analysis.json`.

### Verdict under the pre-declared rule
**No estimator is valid in every cell, so IC-1 adopts no default procedure.** This verdict is final for IC-1.

| Estimator | Invalid cells (of 54) | Where it fails | Median benign power |
|---|---:|---|---:|
| OLS_IID | 21 | any positive dependence | .80 |
| NW_N / NW_A | 21 / 18 | moderate and strong dependence, small n, stale | .81 |
| PW_NW (AR(1)-prewhitened HAC) | 11 | ρ ≥ .95, stale; conservative for overlaps | .81 |
| EWC_T (current default) | 13 | ρ ≥ .95, ρ = .85 at small n, overlap20 at n ≤ 637, stale | .79 |
| EWC_Q12 | 10 | ρ ≥ .95 at n ≤ 637, ρ = .99, stale | .77 |
| CBB (block bootstrap) | 18 | positive dependence; at n = 252 even ρ = .3 | .80 |
| SUBSAMPLE | 52 | almost everywhere (with b = n^⅔ it over-rejects even iid) | .83 |
| EWC_T \| ρ̂ ≤ .7, PW_NW \| ρ̂ ≤ .7, EWC_Q12 \| ρ̂ ≤ .7 | 3, 2, 3 | **only the stale-price DGP** | .79 / .81 / .77 |

### What the results establish
1. **Stale prices are a bias problem, not a variance problem.**
   - With 30% stale strategy prices and a drifting benchmark, every estimator over-rejects (7–10.5% at
     n = 1,095), and the failure grows with n.
   - The reason: the synchronous regression attenuates beta, and the intercept absorbs (1−β̂)·drift.
   - No standard error can fix a biased point estimate.
2. **Near-unit-root persistence (ρ ≥ .95) cannot be calibrated** by any estimator studied at these sample sizes.
   The ρ̂ ≤ .7 gates refuse such series about 100% of the time.
3. **Strong dependence (ρ = .85, 20-day overlap)** is calibrated by EWC_Q12 at n ≥ 637. It is not calibrated by
   any estimator at n = 252. The gates refuse these series.
4. **Excluding stale data**, the gated estimators are valid in every remaining cell. Their power under benign
   conditions is .77–.81 at a true t of 2.5. The cost of gating is refusal under strong persistence. Under
   moderate dependence (ρ = .6) the ρ̂ ≤ .5 gate refuses up to 100% of series, which makes it impractical; the
   ρ̂ ≤ .7 gate does not refuse there.
5. **Wrong-sign control.** Among valid cells, rejection under a negative alpha is at most 0.02%.

## 3. IC-2 (pre-declared after IC-1, before simulation; a new study, not a re-selection of IC-1)

**Question.** Does a Dimson regression (benchmark lags 0–2) remove the stale-price bias? Which gated estimator is
then valid wherever it does not refuse?

**Design.**
- Same DGPs, sample sizes and windows as IC-1; new seed; 10,000 replications.
- Regressions: SYNC and DIMSON2.
- Estimators: OLS_IID, PW_NW, EWC_T, EWC_Q12, and their ρ̂ ≤ .7 gated versions.
- The selection rule is in `ic2.py`.

**Results:** §4, added after the run without editing anything above.
