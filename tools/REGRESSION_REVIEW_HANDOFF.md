# Regression remediation review handoff

Review branch `fix/consolidated-regression`. Tested source checkpoint `cc916e8e28f98c239efbae90b7b347e8cbe45f40`. Base `66de6e453188d8cd9a1f74df1c0efe98d7fdd426`. The tip adds this handoff to the tested source. The branch reapplies the test and harness commits from `bfe302984f72c06699629100ef3a9ae7a4166c08` and adds one OAuth fixture correction. The diff covers 11 test, tool and documentation files before this handoff. Phase 2 production files, status records, and dependency locks match the base.

## Evidence

- Cloud Linux Python 3.12.14, checkout `c07c6cae90438cdd443a231be645673625994602`: targeted synthetic custody CLI rerun passed both matching and mismatched cases under kernel socket denial. The first completes with a receipt only. The second is denied before reservation, with zero grants and no outcome.
- At the tested source checkpoint above, all eight previously failing cases plus the existing MCP research lock test passed in a targeted hash-verified dependency overlay. The overlay used AKShare 1.18.64, FastMCP and FastMCP Slim 3.4.4, MCP 1.28.1 and pinned support packages over the Cloud Python 3.12.14 venv. The OAuth expiry test checks a single attempt for a curated synthetic read and zero dispatch for broker writes. Production controls were untouched. The overlay is partial and has no claim to full lock compliance.
- Cloud predecessor `bfe302984f72c06699629100ef3a9ae7a4166c08` recorded 6,344 passed, 8 failed, 11 skipped across four lanes. These totals describe the historical run. The later targeted results supersede the eight affected cases and are not added to the totals. Cloud raw evidence is under `/workspace/work/final-regression.7BSX5p/` and the publication workspace.
- Claude’s persisted record is `autotrader/PHASE_2_TEST_RESULTS.json` at the published base. Its Python run tested the pre-commit Phase 2 worktree associated with `2b8d1d57440089503ff9a5b65b70016fc11d2cbc` under WSL Python 3.12.14 with single-threaded BLAS. It records 600 passed, 1 failed (custody), 1 skipped. The reported later exit-zero run has no matching persisted log or exact checkout in the available evidence. This overlapping Python count is reported separately.
- The same persisted record reports frontend build success and 277 passed on Windows Node 26.14 using the npm lock and . It reports TradingAgents 576 passed, 2 skipped on Python 3.11.18 with the Longbridge block excluded. Exact execution SHAs for those two runs are unrecorded. Their tracked source and dependency manifests are unchanged from the Phase 2 checkpoint to the review branch. Neither suite was repeated.

## Review and integration

Independently review the diff against `66de6e4`, especially matching receipt-only completion, mismatch denial, zero grants and no outcome. GATE-CUSTODY-001 remains open pending that approval. Full agent qualification remains blocked by unavailable  in the hash lock and the absence of a complete locked agent run. Any lock change needs owner review. See `tools/REGRESSION.md` for execution commands.

After approval, fetch the current canonical branch and the review branch. Verify that the canonical head is an ancestor of the review tip before any fast-forward integration. If it advanced independently, reconcile in a fresh worktree and revalidate affected changes. Preserve Phase 2 status records until the independent gate decision is recorded. Founder authorization here covers the isolated branch publication.

## Transfer

The Cloud HTTPS push returned HTTP 403 for `jpezan`. The adjacent Git bundle preserves the review commits. A repository writer can import and publish the original tip with a non-force push, after checking that the destination review branch is absent or can fast-forward:

```sh
git fetch origin research-validation-v2
git bundle verify /path/to/consolidated-regression.bundle
git fetch /path/to/consolidated-regression.bundle refs/heads/fix/consolidated-regression-publication
git merge-base --is-ancestor origin/research-validation-v2 FETCH_HEAD
git push origin FETCH_HEAD:refs/heads/fix/consolidated-regression
```
