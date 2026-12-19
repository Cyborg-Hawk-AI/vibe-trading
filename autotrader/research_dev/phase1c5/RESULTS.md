# Phase 1C.5 development results — 2026-12-14

**Development evidence only. Nothing here is qualified.** Claude wrote the implementation, chose
the development seed by a public rule and evaluated the results. Qualifying any family needs:

- a locked confirmation;
- an independent seed;
- an independent reviewer's decision.

None of these exists for Phase 1C.5.

- **Pre-registration:** `PREREGISTRATION.md` and `prereg.py`, committed at `e483645` before any outcome was computed.
- **Results:** `results/{alpha,tail,family,selection,eligibility}.json`, each bound to `prereg.digest()`.
- **Mechanical evaluation:** `results/evaluation.json`, from `evaluate.py`.
- **Deviations:** `results/deviations.json`. Five entries; none changes a disposition.
- **Compute:** `results/cpu_ledger.json`. 4,707 of 5,400 CPU-s used, against a stop threshold of 4,860. No money spent. Local WSL only.
- **Data:** synthetic only. No market data was accessed. No protected period was touched.
- **Separation from 1C.4:** none of this used the signed-for Phase 1C.4 budget or the confirmation runner.

## Dispositions against the pre-registered criteria

| Family | Method | Development disposition | Key numbers |
|---|---|---|---|
| A factor alpha | EWC_T (sandwich influence, EWC ν, t(ν)) | **development-supported** | 16/16 in-scope cells inside the windows; size .0456–.0573; refusals 0 |
| A | NW_FB | failed | MA(−) size .031 (too conservative) |
| A | NW_N, HC0_N, OLS_IID | failed | AR(+) size .069 / .113 / .111 |
| A stress | all candidates | reported, not gating | omitted factor: size .074 (n=252), .097 (n=1000). Misspecification is not detectable by any studentizer. Beta break and t₃ residuals: near nominal. |
| B1 tail | D2 at n=252 | **development-supported at levels ≥ 2.5e-4** | 20/20 cells pass at .005, .001, 2.5e-4. At 5e-5, ARMA(−) fails: ratio 1.42 for the mean, 1.26 for Sharpe. |
| B2 FDR | BH_D2 (PRDS) | **development-supported** | max FDR .056 at N=2000; within 2 MC SE in all 36 cells |
| B2 FDR | BY_D2 | **development-supported** | max FDR .019 |
| B2 FWER | BONF_D2, HOLM_D2 | failed the registered rule (exploratory) | Fails in 3 and 4 of 36 cells, all at ρ = 0. Max FWER .054 and .060. This follows D2's single-test size, not the correction. |
| B2 FWER | MAXT_MBB (new, matched studentized) | **failed, eliminated** | Liberal in all 36 cells, FWER .053–.082. Not tuned after outcomes. |
| C selection | HOLDOUT (504 train, embargo 10, single test on 252) | **development-supported** | Null rejection .046–.058 in 12/12 cells; holdout bias within 2 MC SE |
| C | NAIVE | failure demonstrated, now prohibited | null rejection up to 1.000; winner's-curse bias up to +.32 |
| C | HOLDOUT_REUSE5 | failure demonstrated, now prohibited | null rejection .15–.23 |
| C | MAXT_FULL | failed (inherits MAXT_MBB) | null false rejection up to .148 with overlapping labels |
| C | GA / ML search | unresolved | not simulated; allowed only through HOLDOUT with a registered `max_evaluations` |
| D eligibility | screen 1C.5-eligibility.1 | **failed its calibration criterion** (kept as a fail-closed gate, exploratory) | 3 of 68 cells fail. ar_t9 Sharpe n=252 pass rate .852 (Hill threshold too strict). Post-screen size .0385 for MA(−) Sharpe and .0610 for ar_t9 Sharpe, the same as unscreened D2 within MC noise. AR(.9) pass ≤ .003. |
| E governance | capability registry + `request_validation` | implemented, tested | fail-closed; all accepted requests are labelled `exploratory` because nothing is qualified |

## Findings that matter for Phase 2

1. **Factor alpha.**
   - Use EWC_T. Classical and HC0 errors double the size under serial dependence.
   - Fixed-b Newey–West is too conservative under negative autocorrelation.
   - No studentizer protects against an omitted priced factor. The factor set is a registration
     item, not a statistical one.
2. **Strategy families.**
   - FDR control with BH (positive dependence) or BY (any dependence) works at K up to 1000.
   - Strong FWER control is not yet available at the registered precision.
   - Bonferroni and Holm are slightly liberal because D2 itself runs at about .052–.055 in some
     null cells. That is within D2's own development windows but exceeds the stricter FWER rule.
   - The matched-studentized moving-block max-t did not fix the frozen Romano–Wolf's liberal
     size. The likely cause is that b = ⌈n^{1/3}⌉ blocks are too short for AR(.3) plus overlap at
     n = 252–1000. A successor must be pre-registered, not tuned on these outcomes.
3. **Selection.**
   - Only a single-use holdout gives valid inference after search.
   - Reusing the holdout to pick among five finalists already gives 15–23% false positives.
   - In-sample testing after selection is meaningless: 87–100% false positives.
   - Power cost: with overlapping 5-period labels and ρ = 0, picking the planted strategy fails
     often. Correct-pick rate is .37 at K = 1000 and holdout power .27.
4. **Screen.** The screen refuses what D2 cannot handle: AR(.9) and missing or irregular data.
   It is too strict on t₉ Sharpe tails at n = 252 and cannot fix D2's own small-cell noise.
   Use it as a refusal gate only.

## Reproduction

```
python -m autotrader.research_dev.phase1c5.run {alpha|tail|eligibility|family|selection} --projected <cpu-s>
python -m autotrader.research_dev.phase1c5.evaluate
pytest autotrader/research_dev/phase1c5/tests
```

The runtime is the locked WSL venv: Python 3.12.14, numpy 2.2.6, scipy 1.18.1, single-threaded BLAS,
5 worker processes.
