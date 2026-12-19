# ASTRID Phase 3: pause and resume handoff (paused 2026-12-19)

Development is paused at the founder's request. Nothing was running when the pause was recorded, and no new
experiment or development was started for it.

## 1. State at the pause
| Item | Value |
|---|---|
| Published branch | `research-validation-v2` = `b3831d5` (origin, fast-forward pushes only) |
| `main` | `f8e93e5` (unchanged) |
| WSL integration worktree | `~/projects/vt-integrate`, branch `integrate-codex` at `b3831d5`; clean |
| Windows worktree | `C:\Users\jacki\Projects\vt-rv2`, `research-validation-v2` at `b3831d5`; clean |
| Founder operator checkout | `~/projects/vibe-trading-phase2a` at `491c4da`: ahead 1, behind 15 of origin. Not touched by agents |
| Other worktrees | `~/projects/vt-rv2-fix` (`82284c0`, clean); `~/projects/vt-1c4-confirm` (detached `4bdce06`, clean) |
| Uncommitted changes | none, apart from this file, which is committed with the pause |
| Active processes | none (research, calibration, acquisition, pytest). The acquisition store loop-mount `/var/lib/vibe-acq/store` is passive |

## 2. Local research store (founder-only; never published)
`~/projects/astrid-research/` holds 333 files (67 MB). Its integrity manifest is
`~/projects/astrid-research/MANIFEST.sha256`; the manifest's own SHA-256 is `e95dd462…d4411`.

| Artifact | SHA-256 |
|---|---|
| `results/PC-M6-001/results.json` | `b21f5bba43f4788fff2ff2c0c78068a57fa9e3375e0f3e9d62328a2cce7fbd1a` |
| `registry/alpha_registry.jsonl` (203 entries) | `be7bf4a2e99a3e6cc808d7b0dc6761e490f9a03a08060d69cef2b83f3e2e2ccb` |
| `calibration/IC-1-analysis.json` | `87e3e5b57097ff713c386977f9ea0f1922022bdcaeac53eb1f0cc0d23fac3964` |
| `calibration/IC-2/analysis.json` | `5070aeab7e33bd6eb7048a0e3f59a8cee590f4b308c7bce44a99cb913a0d40cc` |
| `qualification/dataset_evidence.json` | `bd1969c70bd431ce6316dc70dd944cde3939154fa5daf5ea9e468b09ce6d39fe` |

The registry's chain head `entry_sha256` is `eadfbc33cec207b954c593d713e604044e29767248723a4819378e8b66560402`.

**Calibration checkpoints.** IC-1 and IC-2 are each complete: 54 of 54 cell files and no `.tmp` partials. No
calibration run is unfinished. If a run is ever interrupted, re-running the same command resumes it: completed
cells are skipped, and each cell is written atomically through a `.tmp` file and `os.replace`.

**Credentials** stay where they were (`~/.config/vibe-trading/credentials.env`, mode 600; systemd credentials).
None are in Git or in this file.

## 3. Completed work (this phase)
- Codex model-risk remediation `a1c979e` verified and merged (`b054168`), with 19 independent probes (`260f1ef`).
- PC-M6-001: 61/61 EXPLORATORY_REJECTED; now diagnostic-only under the remediated gate; results retained.
- IC-1 (no default estimator) and IC-2 (default `DIMSON2:PW_NW|rho<=.7`). Each design was published before its
  simulation (`260f1ef`, `d90faee`).
- Deliverables `autotrader/phase3_completion/01–16`; `PHASE_3_SPEC_ADDENDUM_002.md` (DRAFT, not in effect).
- 1C.5-final.2 runner rehearsal: 86/86 blocks; projected 6,129 CPU-s against the proposed 9,000 cap.
- Full autotrader suite: 613 passed, 1 skipped (about 6.5 min).

## 4. Outstanding defects and caveats
1. **`crypto_m6.registration()` aliasing.** It returns the module-level `GRID` by reference. The test was fixed
   (`b3831d5`); the registered module was deliberately left unchanged. Any new caller must copy before mutating.
2. **The IC-2 default needs its own locked confirmation** (spec §12.6) before any holdout use. Until then, results
   from it are development evidence only.
3. **Residual Dimson bias.** IC-2 shows a residual bias of about 4.8 Monte Carlo SE (≈5% of a single sample's SE).
   It is within the size window but should be monitored in any follow-up study.
4. **Unverified capital-efficiency inputs.** Fixed fees, minimum order size and fractional-share availability are
   UNVERIFIED scenario inputs.
5. **Databento.** Attempts are recorded only in the root acquisition store. The expected charge is $0; portal
   confirmation is pending.

## 5. Pending integration packages
- None pending. The Codex model-risk bundle (`a1c979e`) is integrated.
- `fix/consolidated-regression`, which Codex reportedly published, has never appeared on origin. Re-check with
  `git ls-remote origin` before assuming it exists.
- No Yaz branches or commits exist on origin.

## 6. Remaining blockers (all external; see `phase3_completion/16_FOUNDER_ACTION_CHECKLIST.md`)
- **Founder:**
  - confirm Databento consumption on the portal;
  - rebase `~/projects/vibe-trading-phase2a` (ahead 1 / behind 15);
  - run the operator session and its typed approvals;
  - decide on Addenda 001 and 002 and the account fee plan.
- **Reviewer:** 1C.4/1C.5 signing sessions (including the 1C.5 ledger signature) and dataset evidence pinning
  (namespace `vibe-trading-phase3-evidence`).
- **Custodian:** designation, keys and prospective holdout collection.
- **Phase 4:** a validated candidate plus founder and employer-compliance approvals.

## 7. Restart instructions
1. **Check the store.** `cd ~/projects/astrid-research && sha256sum -c --quiet MANIFEST.sha256` prints nothing
   when every file is intact.
2. **Sync the code.**
   - `cd ~/projects/vt-integrate && git fetch origin && git status`
   - Confirm `origin/research-validation-v2` is still `b3831d5`, or review any new commits first.
   - `git merge --ff-only origin/research-validation-v2` if it moved.
3. **Re-verify.**
   - `PYTHONPATH=. ~/projects/research-venv/bin/python -m pytest -q autotrader/tests` should give 613 passed,
     1 skipped.
   - For calibration code, use `~/venvs/vt1c4lock/bin/python` with
     `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1`.
4. **Read** `phase3_completion/01_PHASE_3_COMPLETION_REPORT.md`, `15_COMPLETION_MATRIX.md` and `16`.
5. **Resume only from an external unblock.** Real-data strategy research stays closed until the reviewer pins
   dataset evidence and the remediated gate opens a pathway. Do not relabel searches as diagnostics.
6. **Publishing flow.**
   - Commit in `vt-integrate` with the identity in the handoff.
   - `git bundle create <scratch>/x.bundle origin/research-validation-v2..HEAD`.
   - From Windows `vt-rv2`: fetch the bundle, check it is a fast-forward, run gitleaks, then
     `push <sha>:refs/heads/research-validation-v2`. Never force-push; never touch `main`.

Standing constraints are unchanged:
- no holdout access, no unsigned confirmations, and no agent signatures;
- sudo, keys and typed approvals are founder-only, and `wsl -u root` is never used;
- $0 spend and no orders;
- restricted data and derived values stay local.
