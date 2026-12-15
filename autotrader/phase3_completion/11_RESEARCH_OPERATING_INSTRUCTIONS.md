# Research operating instructions (Phase 3)

## Order of operations for any new hypothesis
1. **Inventory.**
   - Add an entry to `autotrader/phase3/hypothesis_inventory.py` with every field: rationale, signal, return source,
     datasets, holding period, execution, parameter space, configuration count, benchmark, failure modes, CPU
     estimate, plausibility, executability and gates.
   - Mark duplicates with `duplicate_of`.
   - Inventory configurations count toward the family budget once registered.
2. **Gate check.** `pathways.eligibility(state, trusted_evidence_sha256=<reviewer-pinned digests>)` must return
   `development_discovery: eligible` for the pathway.
   - The pinned digests come from the reviewer's signed list, never from repository state.
   - If the gate is closed, stop: do not run "diagnostics" that select strategies.
3. **Registration.**
   - Generate the family with `hypothesis_grammar.generate`.
   - Write `autotrader/phase3/registrations/<FAMILY>.json`, including the selection rule, status rule, seeds,
     cost model and search budget.
   - Commit and **publish before touching data**.
   - Later families in the same mechanism count all prior trials (PC-M6-001 = 61) in their multiplicity and DSR.
4. **Run.**
   - The evaluation refuses to run if the registration file differs from code.
   - Record any implementation deviation in `<FAMILY>.deviations.json` before computing outcomes, with an
     outcome-exposure statement.
   - Never rerun with a more favourable configuration.
5. **Inference.**
   - Use the Addendum 002 applicability procedure (IC-1). If its gate refuses, the result is "not testable", not
     "insignificant".
6. **Record.**
   - Append every configuration to the local alpha registry (`phase3/alpha_registry.py`, hash-chained).
   - Publish only the public view: statuses and criterion ids.
7. **Promotion.**
   - `EXPLORATORY_PROMISING` → `CONFIRMATION_PENDING` needs a signed confirmation authorization.
   - `HOLDOUT_PENDING` needs a signed confirmation result.
   - `INDEPENDENTLY_VALIDATED` needs the custodian's holdout receipt.
   - The registry refuses these statuses without the evidence digest.

## Data rules
- Snapshots are content-addressed under `~/projects/astrid-research/snapshots/`. Never forward-fill. Record gaps.
- Alpaca-derived data and every metric computed from it are founder-only. Keep them local and never share them
  with Yaz.
- FairOnChain derivatives carry the CC BY-SA attribution and share-alike obligations.
- Never access, reconstruct or approximate the custodian holdout.

## Compute rules
- Measure first. This machine has 6 cores / 12 threads and about 7.8 GB visible to WSL. Use 4 workers, keep
  memory under 60% (about 4.7 GB), and set `OMP_NUM_THREADS=1`.
- Checkpoint per cell or block with atomic writes; on resume, skip completed work. Signed protocols (1C.4/1C.5)
  use only their own runners and budgets.
- Run nothing in the cloud, spend $0, and let the scheduler (`hypothesis_inventory.schedule`) launch nothing:
  it only orders work whose gates are open.

## Publication
- Prepare commits in WSL `~/projects/vt-integrate`.
- Bundle them to the Windows `vt-rv2` checkout.
- Before pushing: `git bundle verify`, a fast-forward check and gitleaks.
- Push non-force to `research-validation-v2`. Never touch `main`.
