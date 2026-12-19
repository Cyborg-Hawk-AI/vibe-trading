# Phase 1C.5 confirmation protocol (frozen; the reviewer approves this file's SHA-256)

Version `1C.5-final.2`. Signature namespace `vibe-trading-1c5`.

This protocol confirms only the families that met their development criteria in
`../results/evaluation.json`. Everything that failed or stayed exploratory is excluded:
- MAXT_MBB;
- BONF_D2/HOLM_D2 FWER;
- NW_FB and the other alpha baselines;
- the eligibility screen.

A numerical pass is evidence for the independent reviewer. It is not a qualification.

## 1. Claims

| ID | Method | Claim |
|---|---|---|
| C5-A | EWC_T factor-model alpha (`phase1c5/alpha.py`) | size and one- and two-sided coverage hold in all in-scope cells |
| C5-B1 | D2 one-sided t (`phase1c5/common.py`), n = 252 | rejection rate at a = .005, .001 and 2.5e-4 stays calibrated for mean and Sharpe |
| C5-B2 | BH_D2 and BY_D2 (`phase1c5/multiplicity.py`) | FDR ≤ .05, with tolerance |
| C5-C | HOLDOUT selection protocol (`phase1c5/selection.py`) | null rejection ≤ .05 and an unbiased holdout estimate |

## 2. Matrix (`design.py`; its digest is part of the approval)

Cells come from `phase1c5/prereg.py` (digest-locked) and are listed in their fixed order.

| Claim | Cells | Block size × blocks | Replications per cell |
|---|---|---|---|
| C5-A | 16 = 4 residual processes × 2 designs × n ∈ {252, 1000} | 10,000 × 20 | 200,000 |
| C5-B1 | 10 in-scope DGPs (mean and Sharpe from the same draws) | 200,000 × 20 | 4,000,000 |
| C5-B2 | 36 family cells (K, n, ρ, π₁), without MAXT | 100 × 100 | 10,000 |
| C5-C | 24 selection cells (K, ρ, return type, null/planted), without MAXT | 100 × 100 | 10,000 |

The total is 43,800,000 replications. C5-A covers the effects 0, .10 and .15 residual SD, applied
as exact shifts of the same draws.

## 3. Execution

### Seeds

The reviewer generates a 63-bit seed and a 16-byte salt on their own machine. They publish
`sha256("{seed}:{salt_hex}")` before the lock commit, and reveal the seed only after it.

Block b of cell i of claim c uses
`PCG64(SeedSequence([seed, stage(c), i, b]))`, where stage(C5-A, B1, B2, C) = 1, 2, 3, 4.

Each block calls the registered development cell function unchanged, with this generator in place
of the development seed. Blocks are independent, so counts add and block means are i.i.d.

### Runtime

- Python 3.12.14, numpy 2.2.6, scipy 1.18.1, x86_64.
- OMP, OPENBLAS and MKL threads = 1.
- Spawned workers.

### Caps

The runner enforces the signed caps through the Phase 1C.4 monitors:
- CPU: aggregate /proc CPU, polled every 0.25 s, plus RLIMIT_CPU;
- RAM: PSS;
- storage: run-directory bytes.

A block is admitted only if its projected cost fits under the CPU cap.

### Checkpoints and resumption

Each accepted block binds the authorized inputs and deterministic seed stream to canonical
output statistics. The lock, authorization package, version and execution identity are
bound to the checkpoint. The owner budget command requires `--output /absolute/run/path`
and signs the canonical directory digest. A single writer owns that directory.

The reviewer independently reconciles each stopped checkpoint and signs its exact
`ledger.json` with the existing SSH signature namespace. Retain the signed ledger and
its SHA-256 independently. Example signing command for the reviewer:

```sh
ssh-keygen -Y sign -f /path/to/reviewer-key -n vibe-trading-1c5 /absolute/run/path/ledger.json
```

Resume and assessment require `--checkpoint-sha256` from the independently retained
latest checkpoint. A fresh run omits this argument. Resume refuses unsigned, running,
mismatched or incomplete ledgers with orphaned
files. Abrupt interruption requires independent accounting before any recovery.
Assessment requires the latest signed complete checkpoint and validates every block
before computing rates. Reviewers may assess a copy. A signed older snapshot is not
a safe rollback and must be refused by the independently retained checkpoint registry.
The local poller supplements external aggregate limits. The filesystem alone cannot
prove compute lifetime, anti-rollback or provenance against a privileged host.
Earlier protocol versions require fresh approval and a new lock for this revision.

### Proposed budget

| Item | Proposed cap |
|---|---|
| CPU | 9,000 CPU-s |
| RAM | 1,536 MiB aggregate PSS |
| Storage | 50 MiB |
| Workers | 3 |
| Cost | $0 |

The rehearsal (public seed 0, one block per cell, 2026-12-15) measured:
- projected full cost of 5,972 CPU-s: C5-A 923, B1 742, B2 1,619, C 2,689;
- peak aggregate PSS of 833 MiB.

## 4. Acceptance (`assess.py`; reads only block files)

Clopper-Pearson (CP) bounds use the Phase 1C.4 `evidence.cp_lower` and `evidence.cp_upper`.
Simultaneity is Bonferroni within each claim. A claim passes only if every row passes.

### C5-A

The rule follows Phase 1C.3: two-sided simultaneous CP with tail .05 / (16 × 8).

In every cell and effect:
- refusals: the CP interval ⊂ [0, .005];
- two-sided and one-sided coverage: the CP interval ⊂ [.935, .965];
- size (effect 0 only): the CP interval ⊂ [.04, .06].

Refused replications widen the upper bound of each endpoint.

### C5-B1

For every DGP, estimand and level a:
- the rejection rate is at most 1.2a;
- the one-sided simultaneous CP upper bound, with tail .05 / (10 × 2 × 3), is at most 2a.

Refusals count as rejections in the upper bound.

### C5-B2

For BH_D2 and BY_D2 in every cell, the false discovery proportion is averaged within each block.

Across the 100 independent blocks, the one-sided t upper bound with tail .05 / (36 × 2) must be at
most .06.

### C5-C

Every null cell must satisfy both conditions:
- HOLDOUT rejection: the one-sided CP upper bound, with tail .05 / 12, is at most .06;
- the mean holdout-estimate error is within 3 Monte Carlo SE of 0, using batch means over the
  100 blocks.

Every planted cell must satisfy the same bias condition.

## 5. Classification after the run

1. If `assess.py` gives a claim `numerical_pass`, the independent reviewer may mark it
   **qualified** for the stated scope only. They record the decision in a signed decision file.
2. If `assess.py` gives a claim `numerical_fail`, the claim stays development-supported at most,
   and the failure is reported.
3. Neither the founder nor any agent may change a classification.

These rules are fixed:
- No re-runs with a new seed.
- No changes to cells, acceptance rules or code after the lock.
- No partial reporting.
- Any deviation voids the confirmation. It must be disclosed in `deviations.json` and needs a new
  protocol version.
