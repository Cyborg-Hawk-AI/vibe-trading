# Phase 1C.5 confirmation: consolidated authorization package (PROPOSAL, not launched)

> **Update 2026-12-15.** The locked runner now exists in `final/`. Its protocol is `final/PROTOCOL.md`. The measured
> budget proposal is 9,000 CPU-s / 1,536 MiB / 50 MiB / 3 workers / $0, replacing section 2. Signing is consolidated
> with Phase 1C.4 into two pre-run sessions; see `autotrader/REVIEWER_CUSTODIAN_ONBOARDING.md` section 7.

Status: proposal. **No Phase 1C.5 confirmation has been run, signed or implemented as a locked
runner.** This package is separate from the Phase 1C.4 package
(`phase1c4/final/APPROVAL_PACKAGE.md`) and from its signed budget of 4,200 CPU-s. Nothing here
draws on that budget.

## 1. What would be confirmed

Only families that met their development criterion are proposed for confirmation. Failed and
exploratory methods are not proposed: MAXT_MBB, BONF_D2/HOLM_D2 FWER, NW_FB and the other alpha
baselines, and the eligibility screen. Each needs a new pre-registered design first.

| ID | Claim | Matrix | Replications | Acceptance (proposed; to be fixed by the reviewer) |
|---|---|---|---|---|
| C5-A | EWC_T factor alpha: size, two-sided and one-sided coverage | the 16 in-scope cells of PREREGISTRATION §A, effects 0/.10/.15 by exact shift | 200,000 per cell | 1C.3 rule: simultaneous CP over all cell × metric tests; size [.04,.06], coverage [.935,.965], refusals ≤ .005 |
| C5-B1 | D2 extreme-tail calibration at .005, .001, 2.5e-4 (n = 252) | the 10 in-scope DGPs × mean/Sharpe | 4,000,000 per cell | rate ≤ 1.2a by point estimate and simultaneous CP upper ≤ 2a |
| C5-B2 | BH_D2 (PRDS) and BY_D2 FDR ≤ .05 | 36 family cells of §B2 | 10,000 per cell | simultaneous one-sided upper bound on FDR ≤ .06 |
| C5-C | HOLDOUT selection: null rejection ≤ .05 and unbiased holdout estimate | 24 selection cells of §C (MAXT_FULL removed) | 10,000 per cell | simultaneous CP upper bound on null rejection ≤ .06; \|bias\| ≤ 3 MC SE |

## 2. Budget proposal (owner decision)

Estimates come from measured development timings on this machine
(`results/*.json` `cpu` fields, plus timing runs logged in the ledger). Intermediate K values are
interpolated.

| Part | Estimate (CPU-s) |
|---|---|
| C5-A | 1,124 (3.51 s per 10k-replication cell × 20 × 16) |
| C5-B1 | 974 (24.4 s per 10⁶ × 4 × 10) |
| C5-B2 | 1,472 (per-replication 1.1–10.7 ms by K; 36 cells × 10,000) |
| C5-C | 1,928 (per-replication 1.1–19.1 ms by K; 24 cells × 10,000) |
| **Total** | **≈ 5,500** |

The proposed caps are:

- 7,200 CPU-s, giving 30% headroom with a fail-closed stop at 90%;
- 512 MiB aggregate RAM;
- 50 MiB run storage;
- 3 workers;
- **$0**.

Wall time is about 35–45 minutes on the local machine. No cloud instances and no market data are
needed.

## 3. Engineering still required before any signature

1. Implement a locked `phase1c5/final` runner on the same pattern as `phase1c4/final`:
   - per-block seeds from a committed salt;
   - checkpoint and resume;
   - an independent assessor;
   - CPU, PSS and storage monitors.
   It needs the implementation digest and its tests. Claude can do this without authorization.
2. Freeze the acceptance rules in a `PROTOCOL.md` whose SHA-256 the reviewer approves.

## 4. Human interactions needed (minimum)

Phase 1C.4 and Phase 1C.5 can share one reviewer key and one owner key. One `allowed_signers`
file covers both.

| Round | Who | What | Covers |
|---|---|---|---|
| 1 (available now) | reviewer | review the 1C.4 package; sign approval and seed commitment | 1C.4 |
| 1 (available now) | Jackie | sign the designation (owner key, reviewer key) | 1C.4 and 1C.5 |
| 2 | reviewer | sign the 1C.4 seed reveal after lock | 1C.4 |
| 2 | Jackie | sign the 1C.4 budget (4,200 CPU-s, as already approved in words) | 1C.4 |
| 3 (after the 1C.5 runner exists) | reviewer | approve the 1C.5 protocol and implementation digests; commit the 1C.5 seed | 1C.5 |
| 3 | Jackie | sign the 1C.5 budget (7,200 CPU-s proposal above, or as amended) | 1C.5 |
| 4 | reviewer | 1C.5 seed reveal after lock; qualification decisions for 1C.4 and 1C.5 after the runs | both |

Claude cannot perform or substitute for any of these signatures or decisions.

## 5. Open questions for the reviewer

- Is FDR (BH/BY) an acceptable family-level claim for Phase 2, given that strong FWER control is
  not development-supported?
- C5-B2 acceptance: is the simultaneous FDR upper bound ≤ .06 appropriate, or should the window
  be [0, .05] with more replications?
- Should a successor max-t be pre-registered for a separate development round (Phase 1C.6)? An
  example is block length by a data-driven rule, or a double bootstrap. Approving that round
  would need its own budget.
