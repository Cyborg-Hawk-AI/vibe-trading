# Phase 1B integrated architecture and traceability

## Data flow and ownership

    Authorized train-only files
      -> footer boundary and predeclared per-instrument manifest
      -> common calendar grid and causal lead-in
      -> journaled proposal, intent, worker dispatch and outcome
      -> open-only execution, completed-bar marks, atomic evidence objects
      -> verified training board and training-only feedback
      -> frozen executable candidate with original evidence and runtime identity
      -> independent signer approves exact candidate and exact protocol digest
      -> independently operated custody worker reserves a single-use access grant
      -> private authorized file hash, calendar validation and frozen execution
      -> private execution and diagnostic evidence plus custody ledger
      -> public attempt ID and coarse status only

Protected dates fail closed in ordinary runners and readers. Paper applies the
historical lock and externally configured signed prospective blackouts to its
entire authorized window, supplied indicator history, and on-disk row-group
ranges before payload decode. A prospective holdout seal commits exact
metadata on the custodian ledger and cannot authorize a validation read. Live
order APIs, direct SDKs, remote MCP broker dispatch, TAP, scheduled runner
and cancellation paths remain locked throughout research.

The research database and sidecar can be edited by a sufficiently privileged
local operator. Journal checkpoints, candidate approvals, dataset reviews and
real protected payloads require independent retention and control. The external
host pins the Ed25519 public key, service runtime, one authoritative custody
ledger and the protected read-only volume. It never uses researcher-supplied
paths to that volume. This review exercised generated datasets in a separate
synthetic subprocess. Independent real-data custody was not provisioned.

## Traceability to the approved Phase 1B requirements

| Requirement | Implementation and evidence | Main tests |
| --- | --- | --- |
| B1 protected partition governance | research_access, paper_boundary, validation_custody, signed release approvals and atomic grants | test_research_isolation, test_validation_custody, test_batch1_policy |
| B2 live isolation | Hard research routing denial across standalone, service, SDK, runner, API, MCP and TAP paths | test_research_order_lock, test_batch1_policy, native API denial, prior Batch 1 mutations |
| B3 common scored windows | scored_cohort, exact calendar coverage, fixed lead-in and starting capital | test_scored_cohort, test_optimize_loop |
| B4 complete trial accounting | Journal, verified projections, attempt IDs, retry context, lifecycle records, response origin and redaction | test_journal, crash and checkpoint cases, prior addenda |
| B5 return retention | Atomic objects, exact scored observations, realized/unrealized and cost reconciliation | test_execution_evidence, private custody evidence, serial/parallel comparison |
| B6 candidate integrity | Actual executable bytes, runtime identity and independent exact-match approvals | test_validation_custody, evidence and runtime mutation checks |
| B7 dataset provenance | Dataset and instrument maps, approved manifest digest, calendar and policy validation | test_dataset_manifest, test_research_isolation |
| B8 test hardening and advanced diagnostics | Strict schemas, replay-bound private diagnostics, integrated regressions | test_diagnostic_schema, test_validation, mutation logs and comparison CSV |
| B9 comparable fitness | Interval-specific populations, experiment-scoped rankings, shared cohort capital | test_optimize_loop, test_scored_cohort |
| B10 market calendars | Exchange sessions, explicit 24/7 convention, DST, causal exits and decision clocks | test_dataset_manifest, test_scored_cohort, test_execution_causality |

## Schemas and runtime

The Batch 1–7 documents specify the artifact and boundary contracts. journal.py
and registry.py define journal, lineage and projections. dataset_manifest.py
defines approval and dataset schemas. execution_evidence.py defines economic
reconciliation and content-addressed events. candidate_identity.py binds the
executable and measured runtime. validation_custody.py defines authorization
versions, access ledger and private bundles. diagnostic_schema.py defines method
records, metric domains and computational floors.

Runtime identity hashes the Python executable, covered installed dependency
files, first-party engine and validation source, and selected timezone data.
It cannot attest to privileged host behavior or the identity of every host
library. Exact replay requires the original approved data, effective
configuration and matching runtime. Ledgers and evidence need durable backups
and an independent restore protocol.

Phase 1C still needs calibration of significance, effective sample size,
annualization, benchmarks and multiplicity. Current thresholds govern sample
computability or descriptive training heuristics. The historical holdout
remains potentially exposed diagnostic data. Private diagnostic outputs carry
no promotion or live-execution authority.

## Regression reconciliation

The research lock retains precedence. The 78 classified policy conflicts were
legacy asserts about dormant broker behavior. The named tests now explicitly
declare a scoped simulation fixture. It confirms the research lock first,
denies network sockets and replaces only specific test-local aliases. Original
assertions still exercise permit counts, failure handling, mandates,
idempotency and TAP polling. Separate native policy tests exercise actual
refusal with credential, callback and transport traps. An additional API test
checks refusal before consulting the mandate or broker.

The two MCP baseline tests now construct the synthetic exception using the
installed SDK's constructor signature and preserve discovery retry assertions.
The Futu baseline case controls the gateway-down probe and verifies the public
status envelope. These corrections are limited to tests. The broad regression
comparison records remaining failures.

The first broad comparison exposed additional legacy assertions for advisory,
quantity quoting, HALT, connector runner capability and loopback authentication.
Their simulated checks use the same explicit fixture. The standalone
diagnostic CLI now tests that nonfinite kernel results become incomplete
diagnostic records inside strict JSON. The native production-lock coverage
continues to run with the real lock installed. No production routing code was
altered by regression reconciliation.

The broader socket-denied suite also exposed a misleading Futu dual-size
fixture. Dormant Futu behavior ignores notional when quantity is present, so
a generic error from a blocked gateway did not test size rejection. That case
now asserts the native research refusal with credential and gateway traps.
Other connectors retain their explicit downstream size-validation assertions.
The Futu dormant dual-size semantics remain a Phase 9 review item.
