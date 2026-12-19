# Phase 4 readiness specification (NOT ACTIVATED)

Phase 4 (paper and then live execution) stays gated on:
1. a Phase 3 candidate that is INDEPENDENTLY_VALIDATED (signed confirmations plus a custodian holdout pass);
2. founder approval;
3. employer compliance approval.

None exists. This document and `autotrader/phase4_readiness/` prepare only components that do not depend on
any of these. They are validated with synthetic fixtures and a mock broker. There are no network calls, no
credentials, no paper brokerage orders and no deployment.

## Reuse map (no platform rewrite)

| Need | Existing component | Status |
|---|---|---|
| Order routing interlock | `autotrader/live_connector.py` (disabled; every order re-checks interlocks; audit JSONL) | keep disabled; Phase 4 wraps it |
| Append-only research accounting | `autotrader/journal.py`, `autotrader/registry.py` | reuse for the strategy lineage |
| Content-addressed evidence | `autotrader/execution_evidence.py` | reuse for paper-run evidence |
| Shadow paper evaluation | `autotrader/paper_trader.py`, `paper_boundary.py` | reuse once a validated candidate exists |
| Cost model | `autotrader/economics.py` (verified fees + declared assumptions) | reuse |
| Order ledger, state machine, idempotency, recovery, risk engine, kill switch, reconciliation, decay monitor | **new** `autotrader/phase4_readiness/core.py` | reference implementation, mock-only |

## Requirements and how they are met (tests in `autotrader/tests/test_phase4_readiness.py`, 10 passing)

| Requirement | Design | Verified by |
|---|---|---|
| Activation gate | `ActivationGate` needs Phase 3 qualification, founder and employer-compliance evidence digests, and mode `mock`. Otherwise every order is refused | unactivated and non-mock modes refuse |
| Persistent order ledger | Append-only, hash-chained JSONL; state is rebuilt from the file on restart | a restart gives an identical state; a tampered ledger refuses to trade |
| Idempotency / duplicate-order prevention | `client_order_id` is unique in the ledger and at the venue; a retried intent returns the existing state | a duplicate `place` creates no second venue order |
| Duplicate fills | Fill ids are deduplicated; overfill raises | the same fill id is applied once; overfill is refused |
| Order-state recovery | Legal-transition table; a lost acknowledgement or disconnect goes to `UNKNOWN`; `recover()` resolves it from venue status and never resubmits blindly | the lost-ack and disconnect paths resolve without a duplicate |
| Exposure limits, no shorting | Per-symbol and gross notional caps; sells below zero are refused | refusal tests |
| Daily loss limit | Realised P&L for the day versus the limit | refusal test |
| Kill switch | A file-presence switch checked before every order | refusal test |
| Stale data | Order refused when the age of the market-data timestamp exceeds the limit | refusal test |
| Position reconciliation | Ledger fills vs broker positions; any break is reported per symbol | break detected |
| Strategy decay monitoring | One-sided CUSUM of the live mean against the registered expectation (k = .5 sd, h = 7: in-control ARL ≈ 7,000 periods) | no alarm on 500 in-control days; alarm within 60 days of a 1-sd shift |

## Still required before any paper run (blocked or not yet built; deliberately deferred)
1. **Venue adapter for paper trading.** It needs founder and compliance approval and paper credentials. It is not
   built: building it now would create an order path without approval.
2. **Independent risk process.** A separate process or account that holds the kill switch and limits. This is a
   deployment-time item.
3. **Operational monitoring and alerting.** Heartbeats, data-feed lag, reconciliation breaks, decay alarms.
4. **Performance attribution in paper.** Reuse `phase3/crypto_m6.jensen_alpha`, or the Addendum 002 procedure,
   against the registered benchmark.
5. **Compliance record.** The employer's written approval of personal trading or automated strategies is founder-only.

## Test requirements for activation (to be added to the activation evidence)
- Replay of a recorded day with injected disconnects, duplicate fills, out-of-order acks and stale quotes: zero
  duplicate orders and zero unreconciled breaks.
- Kill-switch latency below one decision interval.
- A daily loss limit breach blocks within the same decision cycle.
- Ledger-corruption recovery drill: trading refuses until manual reconciliation is signed.
