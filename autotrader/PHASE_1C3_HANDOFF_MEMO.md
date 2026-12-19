# Phase 1C.3 — Engineer Handoff Memo

**For:** the engineer picking up this branch
**From:** the autonomous run (2026-12-11)
**Branch:** `phase1c3-results` · **tip commit:** `f4e70f3`
**Scope:** frozen Monte Carlo statistical experiment. **No deployment, no live trading.**

---

## TL;DR

The frozen **Phase 1C.3 Monte Carlo** ran to completion: **360 cells × 35,000 trials
= 12,600,000 replications** of a studentized stationary-bootstrap method for the
per-period mean and plug-in Sharpe. **Result: the method is close to calibrated but
does NOT pass the strict simultaneous acceptance gates** — it is mildly
**anti-conservative** (over-rejects and undercovers) at short horizons, worst under
AR/ARMA/GARCH/heavy-tail dependence. 89/360 cells pass all gates; refusals and power
failures are both **zero**. This is a diagnostic calibration map, not a bug.

---

## What each artifact is

| Path | What it is | In git? |
|---|---|---|
| `autotrader/PHASE_1C3_RESULTS_2026-12-11.md` | The full results report: provenance, headline numbers, the calibration map by DGP, interpretation, acceptance verdict. **Start here.** | ✅ committed |
| `autotrader/phase1c3_evidence/summary.json` | Machine-readable summary: per-cell counts, failed endpoints, provenance, `all_360_complete`. | ✅ committed |
| `autotrader/phase1c3_evidence/master_seed.txt` | The master seed `7519487738292168936` that drives all SeedSequence spawning. | ✅ committed |
| `autotrader/scripts/mc_burst.py` | The AWS spot/on-demand orchestrator used to run it (`push`/`launch`/`status`/`merge`/`run`). Self-contained; does NOT touch the frozen `aws_burst.py`. | ✅ committed |
| `autotrader/state/phase1c3_results/NNNN.json` | **Raw per-cell output**: raw trial flags, counts, provenance, and the `independent_assessment` (re-derived acceptance). Resumable evidence. | ❌ gitignored (180 MB) |
| `autotrader/state/phase1c3_summary.json` | Working copy of the summary. | ❌ gitignored |
| `autotrader/PHASE_1C_PROTOCOL_1C3.md` | The frozen protocol (estimator, matrix, gates). Read for the exact statistical design. | ✅ (ancestor) |
| `autotrader/phase1c3_lock.json` | The machine lock enumerating all 360 cells + the pinned runtime. | ✅ (ancestor) |

---

## Provenance / how to verify

- **Run HEAD:** `6a0633e1c39f4ac469ea4caec878dcdf7d32880d` (tag `phase1c3-locked`)
- **Implementation commit (HEAD^):** `832985f2f2f1d6c14257dfba6a0f916bcdab5f1e`
- **Protocol sha256:** `e31f3135cd669b89fd3602ffadace284b2a4caef7ccc9b6ca961fd7324955220`
- **Runtime fingerprint:** python 3.12.14 · numpy 2.2.6 · scipy 1.18.1 · x86_64
- **Master seed:** `7519487738292168936` · **Resamples/trial:** 1,999

Every cell JSON carries this provenance. The runner self-verifies the git lock
(`HEAD^ == implementation_commit`, clean tree, protocol sha, exact runtime) before
computing — so results are only ever produced from the frozen commit.

To re-derive acceptance independently from the raw counts:
```bash
.venv/bin/python -m autotrader.scripts.mc_burst merge   # downloads cells + re-runs assess()
```
(`assess()` recomputes the Clopper–Pearson simultaneous bounds from raw trial flags;
it does not trust the on-box assessment.)

---

## What the last run produced (the numbers)

Nominal targets: **size 0.05** (accept [0.04, 0.06]) · **coverage 0.95** (accept [0.935, 0.965]) · refusals [0, 0.005].

| Endpoint | Cells failing / 360 | Meaning |
|---|---|---|
| `refused` | **0** | method never degenerated |
| `power` | **0** | detects planted effects at oracle rates |
| `size` | 82 | mostly over-rejects (anti-conservative) |
| `coverage_two` | 251 | undercovers two-sided |
| `coverage_one` | 137 | undercovers one-sided |

Representative observed rates (effect-0 cells): at **n=252**, size ≈ 0.064–0.069 and
two-sided coverage ≈ 0.922–0.928 across iid/AR/ARMA/GARCH/t9 — improving toward
nominal as n → 1000 (size ≈ 0.053–0.057, coverage ≈ 0.940–0.944). **`ma_neg` is the
lone conservative exception** (size ≈ 0.041, coverage ≈ 0.96).

**Operational takeaway:** at short horizons this method is **mildly optimistic** —
Sharpe/significance claims are slightly inflated. Any future inferential gate needs
larger n, a longer Bartlett bandwidth, or widened acceptance to absorb the documented
size distortion. See the full report for the per-DGP table.

---

## Notes for the next engineer

- The 180 MB of raw trial flags are intentionally **not in git** (resumable evidence);
  they live in `autotrader/state/phase1c3_results/` on the run machine and in S3
  (`s3://vibe-trading-ga-465768367549/mc-1c3/results/`).
- The run finished via **checkpointed resume** (cells checkpoint every 100 reps), so
  no completed trial was ever redone. All AWS compute was terminated; nothing is left running.
- This branch (`phase1c3-results`) is a clean pointer at `f4e70f3` for review; the same
  content is also merged on `research-validation-v2`.
- **Do not** modify the frozen protocol/seeds/parameters. Changes require a new protocol
  version and a fresh independent seed.
