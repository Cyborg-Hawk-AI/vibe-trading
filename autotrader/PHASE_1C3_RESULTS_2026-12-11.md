# Phase 1C.3 Monte Carlo — Completed Run (2026-12-11)

**Status:** all 360 cells × 35,000 trials = **12,600,000 replications completed** and independently re-assessed.

## Provenance (frozen, verifiable)

| Field | Value |
|---|---|
| Protocol | `autotrader/PHASE_1C_PROTOCOL_1C3.md` (sha256 `e31f3135…4955220`) |
| Lock commit (run HEAD) | `6a0633e1c39f4ac469ea4caec878dcdf7d32880d` (`phase1c3-locked`) |
| Implementation commit (HEAD^) | `832985f2f2f1d6c14257dfba6a0f916bcdab5f1e` |
| Master seed | `7519487738292168936` |
| Resamples / trial | 1,999 (stationary bootstrap) |
| Runtime | python 3.12.14 · numpy 2.2.6 · scipy 1.18.1 · x86_64 |
| Total replications | 12,600,000 (verified) |

Execution was distributed across AWS spot/on-demand `c7i.24xlarge` nodes from the
`phase1c3-locked` tag only, with the runner's own git/runtime lock gate passing on
every node. Cells checkpointed every 100 replications and were resumed across
interruptions; no cell was restarted from zero after its first partial checkpoint.
Raw per-trial flags are retained as resumable artifacts (not committed to git).

## Headline result

The studentized stationary-bootstrap method is **close to calibrated but does not
meet the strict simultaneous acceptance gates**. Failures are confined to **size**
and **coverage**; there were **zero refusals** and **zero power failures** anywhere.

| Endpoint | Cells failing / 360 | Direction |
|---|---|---|
| `refused` | **0** | never degenerated |
| `power` | **0** | detects planted effects at oracle rates |
| `size` | 82 | mostly **anti-conservative** (over-rejects) |
| `coverage_two` | 251 | **undercovers** (two-sided) |
| `coverage_one` | 137 | **undercovers** (one-sided) |

**Cells passing all gates:** 89 / 360. **Cells with ≥1 failing endpoint:** 271 / 360.

## Calibration map (mean observed rate over the 4 effect-0 cells per group)

Nominal targets: size = 0.05 (accept [0.04, 0.06]); coverage = 0.95 (accept [0.935, 0.965]).

| Case | n=252 size | n=252 cov2 | n=1000 size | n=1000 cov2 | Verdict |
|---|---|---|---|---|---|
| iid | 0.064 | 0.928 | 0.053 | 0.943 | anti-conservative, improves with n |
| ar_pos | 0.066 | 0.926 | 0.056 | 0.940 | anti-conservative |
| ar_neg | 0.064 | 0.928 | 0.055 | 0.942 | anti-conservative |
| ar2 | 0.063 | 0.929 | 0.054 | 0.943 | anti-conservative |
| arma_pos | 0.069 | 0.924 | 0.057 | 0.941 | **most** anti-conservative |
| arma_neg | 0.068 | 0.922 | 0.056 | 0.940 | **most** anti-conservative |
| ar_t9 | 0.066 | 0.924 | 0.056 | 0.942 | anti-conservative (heavy tails) |
| garch | 0.066 | 0.926 | 0.054 | 0.944 | anti-conservative |
| ma_pos | 0.066 | 0.925 | 0.057 | 0.942 | anti-conservative |
| **ma_neg** | **0.041** | **0.960** | 0.045 | 0.958 | **conservative** (overcovers) |

(Sharpe rows track the mean rows closely; mean shown for brevity. Full per-cell
numbers are in `autotrader/state/phase1c3_summary.json` and each cell's
`independent_assessment`.)

## Interpretation

1. **Finite-sample anti-conservatism dominates.** At n=252 the method rejects a true
   null ~6.4–6.9% of the time (nominal 5%) and two-sided intervals cover ~92–93%
   (nominal 95%). The bias shrinks monotonically as n → 1000 but does not vanish.
2. **Dependence and heavy tails worsen it.** Positive AR/ARMA, AR-t₉ and GARCH are
   the worst; the Bartlett LRV with `L=floor(n^(1/4))` under-captures dependence at
   short n, understating the standard error.
3. **`ma_neg` is the lone exception**, running *conservative* (size ~0.041,
   coverage ~0.96) — the negative MA(1) induces a different LRV bias in the
   conservative direction.
4. **Operationally:** a Sharpe/significance claim from this method at short horizons
   is **mildly optimistic** — exactly the false-alpha inflation the protocol was
   built to flag. Any future inferential gate must either enlarge n, lengthen the
   Bartlett bandwidth, or widen acceptance to absorb the documented size distortion.

## Acceptance-gate verdict

Per the protocol's simultaneous Clopper–Pearson rule, the method **does not qualify**
for the locked inferential family at this time. This is a *diagnostic* result, not an
implementation error: the experiment ran exactly as frozen and produced a complete,
reproducible calibration map. As the protocol itself notes, statistical authority
also requires an independently administered approval trust root and frozen claim
family, which remain out of scope here.

## Artifacts

- `autotrader/state/phase1c3_summary.json` — machine summary (counts, failed endpoints, provenance).
- `autotrader/state/phase1c3_results/NNNN.json` — per-cell raw counts, trial flags, provenance, `independent_assessment` (gitignored, 180 MB, resumable evidence).
- `autotrader/state/phase1c3_master_seed.txt` — the master seed.
- Orchestrator: `autotrader/scripts/mc_burst.py`.

**No deployment, no live trading.** Statistics only. Submitted for independent
scientific review per the Master Execution Mandate.
