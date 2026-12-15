# Prepared confirmation signing packages (unsigned; nothing has been run)

The exact commands are in `autotrader/REVIEWER_CUSTODIAN_ONBOARDING.md` §7 (sessions 1, 2, 3, 3b). This page
pins what is being signed. No agent possesses or generates the reviewer's, custodian's or founder's key, and no
agent signs.

| Item | Phase 1C.4 | Phase 1C.5 |
|---|---|---|
| Version | final (unchanged) | `1C.5-final.2` (model-risk remediation) |
| Protocol SHA-256 | `a8ffe2ed396fd4d3c869ef2948c42a0ff3bd68f9d8c67249e3d09d70d06b350a` | `ae6ada1184a0085406cf864336ff49d84d5c034b426cc0de263ced3d7bedee6c` |
| Implementation digest | `4d1d0a5f303af7482806c9797b1e5ceca709a11850976504353e562a23140d1a` | `87933dbf5a1487bfb45b672683af92e7daa85fafb14d01e234a3c9586a149bfc` |
| Matrix digest | `479155b592bd01916da5aadd3451330b15037c843fd39c16e2190bb0935fba61` | `b8ac49cb42f822d7c275f03d35621c904218c06bfb73f8cd1759b652c1dfb52a` |
| Proposed budget (founder signs) | 4,200 CPU-s, 512 MiB, 100 MiB, 3 workers, $0 | 9,000 CPU-s, 1,536 MiB, 50 MiB, 3 workers, $0 (preserved, unsigned) |
| Output binding | — | `/home/jacki/projects/astrid-research/confirmations/1c5-run` |
| Runtime lock | Python 3.12.14, numpy 2.2.6, scipy 1.18.1, x86_64 (`~/venvs/vt1c4lock`) | same |
| Tests at this commit | 48 (1C.4) | 27 (1C.5 final.2) |

## Runner validation (rehearsal; public seed; prints no rates; not evidence)
`runner rehearse` at final.2 ran 1 block per cell, 86/86 blocks, with ledger status `complete`.

| Measure | Value |
|---|---|
| CPU | 133.6 s |
| Peak PSS | 947 MiB (cap 1,536) |
| Storage | 0.05 MiB |

**Projected full run**, from the per-cell first-block CPU times: **6,129 CPU-s**, against the proposed 9,000 cap
(47% headroom). It is consistent with the 5,972 projected under final.1, so the proposed budget is preserved
unchanged. The runner's own per-claim maximum (×1.15) applies only to in-flight admission, not to the projection.

## Minimum human sessions
1. **Session 1 (pre-lock).**
   - Founder: owner-designate for 1C.4 and 1C.5, and (optionally) custodian designation.
   - Reviewer: approve and seed-commit for both.
2. **Session 2 (after lock commit L).**
   - Reviewer: seed reveal for both.
   - Founder: owner-budget for both (1C.5 with `--output`).
   - Then the executor (agent) runs both confirmations under the signed caps.
3. **Session 3 (decisions).** Reviewer:
   - signs the final 1C.5 ledger and retains its digest;
   - re-runs the assessors;
   - signs `decision.json` for both;
   - optionally pins dataset evidence in the same sitting (3b).

The reviewer and the custodian may be one person only if they meet both sets of conditions (onboarding §1), and
they must use separate keys.
