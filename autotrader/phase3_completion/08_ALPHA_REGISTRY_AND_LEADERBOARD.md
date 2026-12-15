# Alpha registry and candidate leaderboard

**Registry.**
- The full record lives locally: append-only and hash-chained, 203 entries, in
  `~/projects/astrid-research/registry/alpha_registry.jsonl`. It holds the founder-only metrics (net performance,
  Jensen alpha, risk, robustness, capacity, half-life) for every trial.
- The public view, `autotrader/phase3/registrations/ALPHA_REGISTRY_PUBLIC.json`, holds identity, status and
  criterion or evidence tags. Its head digest is recorded in that file.

| Status | Count | Members |
|---|---:|---|
| INDEPENDENTLY_VALIDATED | 0 | — |
| HOLDOUT_PENDING | 0 | — |
| CONFIRMATION_PENDING | 0 | — |
| EXPLORATORY_PROMISING | 0 | — |
| EXPLORATORY_REJECTED | 61 | PC-M6-001: 60 configurations + the walk-forward selection |
| DEVELOPMENT_DIAGNOSTIC_ONLY | 1 | the FairOnChain b1 dataset |
| UNTESTED | 19 | inventory A2, A3*, B1, B2, C1, C2, D1, D2, E1, F1, F2, G1, H1, I1 (*A3 is a duplicate of C2), plus the five Addendum 001 family placeholders |

## Leaderboard (all candidates ever evaluated; ranking metrics stay local)

Every evaluated candidate is rejected. Every PC-M6-001 trial failed C1, C2, C3, C4, C6a, C7a, C7b, C9 and C10;
most also failed C8a and/or C8b. The ordering by net Sharpe is in the local report.

Public facts:
- No configuration's net Sharpe is positive.
- 15 configurations had gross Sharpe ≥ 0.5, all eliminated by costs.
- The walk-forward selection lost to passive crypto, and its Jensen alpha is not significant after
  Benjamini–Yekutieli correction.

**Candidates warranting formal confirmation: none.**
