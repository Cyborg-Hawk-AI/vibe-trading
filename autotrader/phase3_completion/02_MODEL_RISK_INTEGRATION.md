# Independent model-risk remediation: integration record

## Provenance checks (all passed)

| Check | Result |
|---|---|
| Archive `model-risk-remediation.tar.gz` SHA-256 | `f939822cc1ef2ae4a69b7412756f5471dfc6bbe20c75bd1b6831ab12e4d92f3f` (matches the expected value) |
| Archive contents vs the unpacked directory | 11/11 files byte-identical |
| Internal `SHA256SUMS` | 10/10 OK |
| Bundle | `git bundle verify` OK; prerequisite `aa0a79b`; single ref `audit/phase3-model-risk` = `a1c979e` |
| Commit chain | `aa0a79b` → `9cc8d31` → `35cc41d` → `a1c979e` (9cc8d31 is an ancestor of the tip) |
| `model-risk.patch` (format-patch, 3 commits) | applied to `aa0a79b`, it gives a tree identical to `a1c979e` |
| Overlap with Claude's work since `aa0a79b` | none (0 shared paths) |

## Integration
- Merge commit `b054168` (no-ff) on top of `6c3f5f3`. There were no conflicts and no force-push.
- `main` is unchanged at `f8e93e5`.
- The bundle was also kept as the local ref `review/phase3-model-risk`.

## Independent verification
These tests were written separately from Codex's own tests: `autotrader/tests/test_model_risk_independent.py`, 19 tests, all passing.

| Remediation claim | Independent probe | Result |
|---|---|---|
| Invalid dossier rejection | Probabilities outside [0,1], ±inf, bool or string metrics, negative half-life, zero rebalance interval: none may reach `eligible_for_holdout` | pass |
| Constant-signal rank correlation | A constant signal gives NaN IC (no spurious value); tied ranks use average ranks (exact known answer); non-integer, bool or zero horizons are refused | pass |
| Malformed hypothesis grids | Empty grid, empty value list, `horizon` key inside the grid, float or bool horizons, empty horizons and NaN values are all refused | pass |
| Dataset identity and independent pinning | Unpinned evidence closes the gate; incomplete evidence is diagnostic-only; power < .8 closes it; ESS below the requirement closes it; two 600-observation batches cannot be summed to meet the 1,000 floor; duplicate batch evidence raises | pass |
| Purpose-specific eligibility | A diagnostic-only record opens `development_diagnostics` and never `development_discovery`; holdout evaluation is always closed at intake | pass |
| Fail-closed handling | All of the above. In addition, the gate re-check of PC-M6-001's stored dossiers (below) | pass |
| 1C.5 signed checkpoint, evidence binding, interrupted resume | Codex's 27 runner/assessor tests pass in the locked runtime: wrong seed or context, substituted or malformed evidence, missing blocks, orphan files, unsigned ledger, wrong external digest, wrong output location, simulated interrupted resume. I read the `runner.py`, `assess.py` and `authorization.py` diffs line by line: the ledger is authenticated before any resume or assessment, and the output directory is bound by the owner's signed budget | pass (code review + tests) |
| PC-M6-001 registration unaffected | The regenerated registration equals the published JSON | pass |

The affected suites were rerun:
- `test_phase3.py`, `test_crypto_m6.py`, `test_alpha_registry.py` and `test_phase2a0.py`: 66 passed, 1 skipped;
- 1C.5 final: 27 passed.

Codex's synthetic calibration was reproduced exactly. All integer counts are identical and the largest float difference is 1e-18. EWC at AR(.85) gives 8.13% size and 91.33% coverage; at ρ=.95 it gives 16.58% and 75.12%.

## Consequences
1. **Phase 1C.5 is now `1C.5-final.2`.**
   - Protocol `ae6ada11…ee6c`; implementation `87933dbf…49bfc`; matrix unchanged (`b8ac49cb…b52a`).
   - Any approval of `final.1` is void.
   - The onboarding package was updated: output directory binding, reviewer-signed checkpoint ledger, and anti-rollback retention.
   - 1C.4 digests are unchanged.
2. **Formal Phase 3 discovery needs reviewer-pinned dataset evidence.**
   - No such pin exists, so every pathway is closed for formal development discovery, and also for diagnostics, until a reviewer pins evidence.
   - This is not a regression: it is the intended fail-closed behaviour.
3. **PC-M6-001 admissibility.**
   - It ran (and completed) under the pre-remediation gate that was canonical at the time (`aa0a79b`). That run was authorized.
   - Under `a1c979e` its input would be diagnostic-only: the batch is incomplete, point-in-time validity is unverified, and power is 0.50 at the target. Its results are therefore **retained as diagnostic evidence**, and none can support promotion.
   - Re-applying the remediated `candidates.evaluate` to the stored dossiers keeps 61/61 `reject`. That includes correcting a defect in Claude's dossier code, which represented an undefined half-life as 0.0 instead of missing.
   - Nothing was rerun or replaced.
4. **Residual risks named by the audit (accepted as external dependencies, not remediable here):**
   - a privileged host or a dishonest reviewer can fabricate a signed story;
   - resource evidence is a monitored ledger, not an attestation;
   - anti-rollback depends on the reviewer retaining checkpoint digests.
