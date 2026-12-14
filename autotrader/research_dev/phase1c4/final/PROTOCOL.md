# Phase 1C.4 final confirmation protocol — D2 (EWC t), mean and Sharpe

**Version:** `1C.4-final.1-reconstruction` · **Status:** prospective, awaiting independent review.
Not approved, not locked, not seeded, not authorized, not run.

**Reconstruction notice.** Codex's reviewed confirmation-preparation commit `9a872509…` (parent
`a2c31f0`) and its `final/PROTOCOL.md` could not be recovered: no local Codex CLI, no local copy,
and the object is not on GitHub. Claude wrote this protocol and the implementation it governs on
2026-12-14 as a **new implementation**. It incorporates the review conclusions relayed by the owner:
- D2 unchanged;
- 200,000 replications per core cell, 360 core cells, 72.2M trials including stress;
- unchanged windows;
- proposed caps of 4,200 CPU-s, 512 MiB RAM, 100 MiB storage, USD 0;
- vectorized computation with verified equivalence;
- separately signed approval, commitment, lock, reveal and budget;
- independent raw-evidence assessment.

Targeted independent review of this implementation is required before approval.

## 1. Methods (two separate qualifications)

Implementation: `final/ewc.py` (frozen copy of development candidate D2; equality test against
`methods.evaluate`).

- Input: x_1..x_n finite, n ∈ {252, 504, 1000}.
- Degrees of freedom: ν = ⌊0.4 n^(2/3)⌋, computed exactly as the largest integer with
  1000ν³ ≤ 64n². This gives ν = 15, 25, 40.
- Basis: φ_j(t) = √(2/n)·cos(πj(t − ½)/n), j = 1..ν.
- **Mean:** θ̂ = x̄; ψ_t = x_t − x̄.
- **Sharpe** (population divisor): θ̂ = x̄/σ̂ with σ̂² = n⁻¹Σ(x_t − x̄)². Then
  z_t = (x_t − x̄)/σ̂ and ψ_t = z_t − θ̂(z_t² − 1)/2, recentred.
- Variance: Ω̂ = ν⁻¹Σ_j(Σ_t φ_j(t)ψ_t)²; se = √(Ω̂/n).
- Critical values: c1 = t_ν⁻¹(.95), c2 = t_ν⁻¹(.975).
- Outputs:
  - two-sided 95% interval θ̂ ± c2·se;
  - one-sided lower bound L = θ̂ − c1·se;
  - reject H0: θ ≤ θ0 iff L > θ0.
- Refusal: non-finite input or estimate, σ̂ = 0, or se not finite or not positive.

## 2. Scope

Strictly stationary, short-memory returns with a positive, finite spectral density of ψ at
frequency zero; finite fourth moments for the Sharpe ratio; n ∈ {252, 504, 1000}. Strong
persistence (development: AR(.9) size .12), infinite fourth moments for the Sharpe ratio,
nonstationarity and other sample sizes are out of scope. Real-data use needs a separate,
pre-registered persistence and data-sufficiency screen, which this protocol does not qualify.

## 3. Matrix (`final/design.py`; digest from `python -m …final.authorization digests`)

**Core (gating): 360 cells × 200,000 replications = 72,000,000 trials.** The cells are those of
the frozen 1C.3 lock, in its order (`confirmation_1c3.matrix()`):
- ten DGPs: iid, ar_pos, ar_neg, arma_neg, arma_pos, ar2, ma_pos, ma_neg, ar_t9, garch;
- n ∈ {252, 504, 1000};
- (mean, 0), (Sharpe, 0), (Sharpe, .5/√252);
- effects 0, .05, .10, .15.

The truth is θ0 + effect; data are the unit-variance DGP draw plus the truth.

**Stress (reported, never gating): 20 cells × 10,000 = 200,000 trials.** These are AR(.6),
AR(.9), GARCH(.02, .08, .90), AR(.3)-t5 and IID t3, at n ∈ {252, 1000}, for (mean, 0) and
(Sharpe, 0), effect 0. **Total: 72,200,000 trials, 380 cells.**

**Data generation** (`final/kernel.py`, constants from `final/generator.py`) is equivalent in
law to the frozen `confirmation_1c3.sample`:
- Linear cases run the frozen `tf2ss` state-space recursion itself, vectorized across rows, from
  an initial state drawn exactly from the frozen stationary covariance. The output is scaled by the
  frozen marginal standard deviation. Given the same state and innovations, paths equal the
  frozen loop to 1e-12 (tested).
- `ar_t9` and `garch` use the frozen recursions, burn-ins and scalings. Rows are bitwise
  identical to the frozen code given the same innovations (tested).
- Stress draws equal the development definitions (`dgp.draw`) to 1e-12 (tested).

## 4. Seeds

- The master seed is a 63-bit integer from the independent reviewer.
- The reviewer publishes the commitment sha256(`"{seed}:{salt_hex}"`) (salt ≥ 16 bytes) before
  the lock, then reveals seed and salt in a signed record that names the lock commit.
- Block b of cell i (5,000 replications) uses `PCG64(SeedSequence([seed, 41, i, b]))`. Rows are
  generated in fixed sub-batches of 1,000, so results do not depend on worker count, scheduling
  or interruptions.
- No other randomness exists.

## 5. Trial evidence and acceptance (unchanged from 1C.3)

- Each trial records one byte:
  - bit 0: rejection;
  - bit 1: two-sided coverage of the truth;
  - bit 2: one-sided coverage of the truth (L ≤ truth);
  - the value 8 alone: refusal.
- Per core cell and endpoint, exact one-sided Clopper–Pearson limits at tail .05/(360 × 8) give
  simultaneous 95% intervals.
- Refusals count as possible events for upper limits.

Each interval must lie wholly inside:

| Endpoint | Window |
|---|---|
| size (effect 0) | [.04, .06] |
| two-sided and one-sided coverage (all core cells) | [.935, .965] |
| refusals | [0, .005] |
| power: **mean** cells of the eight Gaussian linear DGPs at effects .10/.15 | lower limit ≥ oracle − .05, oracle = Φ̄(z.95 − effect·√(n/V_n)) |

- **Mean qualification** requires every gated endpoint of the 120 mean core cells to pass.
- **Sharpe qualification** requires every gated endpoint of the 240 Sharpe core cells to pass.
- They are decided separately.
- At 200,000 trials the simultaneous half-width at the nominal rate is about .0020 for size and
  coverage. A missing, duplicated or mismatched cell, or any runner/assessor disagreement, blocks
  qualification.
- A failed estimand may not be rerun with a new seed, wider windows or a modified method under
  this protocol.

**Development risks the reviewer must accept or reject before approval**
(`PHASE_1C4_DEV_RESULTS.md` §6):
- ma_neg size ≈ .046 and coverage ≈ .955 at n = 252/504;
- mean power at ar_neg, n = 252, effect .10: point margin −.040 against the oracle − .05 gate.

With the 200,000-trial intervals (±.002) these endpoints pass if the true values equal the
development point estimates. They lie within about 1–3 development standard errors of their gates.

## 6. Execution controls (`final/runner.py`)

1. `authorization.verify_all` must pass. It checks:
   - all six signed or derived records and the signatures in namespace `vibe-trading-1c4`;
   - the reviewer key differs from the owner key;
   - protocol, implementation and matrix digests equal the approved and locked values;
   - the lock commit is an ancestor of HEAD, and only the reveal and budget records changed after
     it;
   - a clean tree, the exact runtime (python 3.12.14, numpy 2.2.6, scipy 1.18.1, x86_64), the seed
     matching its commitment, and the order commitment ≤ lock-commit time ≤ reveal;
   - USD = 0 and an unexpired budget.
2. Single-threaded BLAS is required. At most the signed number of worker processes may run. Workers
   are spawned and import only numpy (`kernel.py`, `worker.py`); constants come from the parent.
3. Caps are enforced by a monitor polling every 0.25 s. Aggregate CPU of the parent and workers,
   including earlier sessions, kills all workers at the cap. Aggregate PSS above the RAM cap kills
   all workers. The storage cap is checked before every checkpoint write. Cells are admitted only
   if their projected cost fits.
4. Checkpoint after every 5,000-replication block (atomic replace with fsync). Resume only if spec
   and provenance match and stored counts equal the counts rebuilt from flags.
5. On exhaustion of any cap the run stops, keeps every checkpoint, and writes the exact remaining
   workload to `status.json`. Caps are never raised without a new signed authorization.

## 7. Independent assessment (`final/assess.py`)

- Validate the exact 380-cell matrix, every flag byte, the counts rebuilt from raw bytes,
  provenance and seed provenance.
- Recompute acceptance with the separately implemented `evidence.independent_assess` and compare
  it cell by cell with the runner's stored frozen-1C.3 `assess` output.
- Write `manifest.json` (SHA-256 of every evidence file), `per_cell_summary.json` and
  `assessment.json`, with separate mean and Sharpe numerical verdicts, every failed endpoint, and
  stress results kept apart.
- The independent reviewer re-runs the assessor and decides qualification. A numerical pass is
  not qualification. Qualification never extends to factor alpha, multiple testing, strategy
  selection, live or paper trading, or promotion.

## 8. Authorization sequence (`final/authorization.py`, `final/APPROVAL_PACKAGE.md`)

1. Owner-signed designation of the reviewer.
2. Reviewer-signed approval of protocol digest, implementation digest and commit, and matrix
   digest, with an independence attestation and acceptance of the §5 risks.
3. Reviewer-signed seed commitment.
4. Lock record written and committed (lock commit).
5. Reviewer-signed reveal naming the lock commit.
6. Owner-signed budget naming the lock commit (CPU-s, RAM MiB, storage MiB, workers; USD 0).

After step 6, the executor runs `runner run` and then `assess`, and publishes the evidence.
