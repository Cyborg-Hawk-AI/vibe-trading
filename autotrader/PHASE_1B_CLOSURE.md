# Phase 1B final closure: remediation record

Starting checkpoint `4edd5a77f07373919e3184633379f18969b272bd`, branch
`phase1b-final-remediation`. Implemented by the implementation agent; this
record does not approve itself. Regression results, mutation logs, patches,
bundle and manifest for the exact final commit are kept in the external
review package, not in this repository.

| Commit | Workstream |
| --- | --- |
| `6ee5abf` | A: frozen identity, runtime integrity and signed evaluation clock |
| `df6cc08` | B: research isolation independent of caller flags |
| `a8c042e` | C: diagnostic accounting and quarantine of invalid inference |
| `3d515b2` | D: broker mutation refusal from unidentified MCP servers |
| `4b66d05` | E: defense-in-depth freeze test exposed by safeguard mutation |
| `d004ace` | E: this record, the Phase 1C handoff and traceability update |
| `7c15646` | Final targeted checks: pre-acquisition dates, MCP fail-closed dispatch, managed-only default ranking and registry freeze |
| (final) | Final targeted-check record and traceability update |

## A. Frozen identity and runtime integrity

Implementation (`autotrader/candidate_identity.py`, `strategy_space.py`,
`validation_custody.py`):

- Identity version 2 (`IDENTITY_VERSION`, `RUNTIME_VERSION`). `engine_files()`
  computes the transitive first-party import closure (AST walk over
  `autotrader`, `agent/backtest`, `agent/src`) from the decision roots:
  research code, journal, registry, optimizer, simulator, validation, custody,
  execution evidence and diagnostics. The runtime also hashes:
  - dependency declarations: `pyproject.toml`, `requirements-lock.txt`,
    `autotrader/requirements.txt` and `agent/requirements.txt`;
  - an allowlisted runtime environment (`TZ`, `PYTHONHASHSEED`, thread
    counts, `AUTOTRADER_LLM_DISABLE`);
  - interpreter semantics;
  - startup hooks (`.pth`, `sitecustomize`, `usercustomize`);
  - system zone data.
- Per-dependency payload hash over every on-disk file of each distribution.
  Only installer bookkeeping (`INSTALLER`, `REQUESTED`, `RECORD`,
  `direct_url.json`) is incidental. `METADATA`, unlisted files and payload
  changes are detected. `sys.flags.utf8_mode` is excluded because it differs
  between a C-locale parent and spawned workers without changing executable
  behaviour.
- `runtime_identity_v1()` is retained to audit historical records. A version 1
  identity can never authorize: `verify_candidate` refuses it and names the
  re-freeze path.
- approved_cohort_clock finding: resolved. The template no longer reads an
  injectable attribute. The evaluation clock (`cohort_lead_bars`,
  `cohort_exit_bars`) is part of the rendered executable bytes, and scheduled
  exits must be ordered integer bars inside the approved scored range.
- `bind_evaluation_executable` re-renders the frozen genome for the evaluation
  cohort and allows only the two clock parameters to differ. The validation
  protocol (authorization version 3) signs `cohort_sha256`. Custody refuses a
  different cohort before any protected read and records the bound clock in
  private evidence.

## B. Research isolation

- Every loader registered through `backtest.loaders.registry.register` has its
  `fetch` wrapped (`_protected_fetch`). The wrapper enforces the following
  whether or not the caller passed `strict_dates`:
  - `research_access.require_unprotected_request` refuses protected request
    dates before any provider call;
  - `research_access.require_unprotected_frames` refuses protected rows from
    unbounded, cached or provider-default responses before the caller
    receives them.
- `candidate_identity.is_managed_trial` defines a managed trial: the trial ran
  on its experiment's predeclared scored cohort and retains execution evidence.
  - Rankings put cohort-bound experiments first.
  - Rows and exports state `managed`.
  - Freezing requires a managed trial.
  - `simulate_genome(cohort=None)` outputs and historical uncohorted rows are
    retained, but they cannot displace a managed ranking, be frozen or be
    validated.
- `Registry.gate_passers` is quarantined. It returns nothing, because
  historical flags came from overlapping-window heuristics. The legacy
  `results` table is retained, not deleted.
- Audited consumers:
  - Managed optimizer feedback comes only from in-experiment scored results.
  - Check-in amendments to gene bounds are recorded in each experiment's
    `gene_space` metadata.
  - `lessons.py`, `research_director.py`, `committee.py`,
    `quantum/runner.py` and `scripts/weekly_scorecard.py` read the legacy
    leaderboard. They produce memos and reports only, carry no ranking,
    freezing or validation authority, and receive no gate passers.
  - Direct downloads in `intraday_data.py` already call
    `require_unprotected_range`.
- Sixteen loader unit tests have generated fixtures dated inside the protected
  window. They use `synthetic_dates_in_protected_window`, which first asserts
  the production refusal. Their assertions are unchanged.

These application-level controls do not replace independent storage and
credential isolation of protected data.

## C. Diagnostic mathematics

- Defect 1: `_path_metrics` starts the equity path at initial capital.
  Capital 100 with trade PnL [-10, 0, 0] reports a 10% drawdown.
- Defect 2: `conventional_returns(equity, initial_capital)` keeps the first
  return from initial capital, so 100 followed by [90, ..., 95] keeps -10%.
  The bootstrap kernel and computability checks use it.
- Defect 3: `walk_forward_analysis` measures each segment from the mark
  before it. Adjacent segments share a boundary date, no return is dropped,
  boundary-date trades are counted once, and segment returns compound exactly
  to `total_return`. The schema verifies this reconciliation.
- Segments are labelled `fixed_replay_segments_no_retraining`. They are not
  walk-forward validation.
- Diagnostic schema version 2 quarantines the invalid methods:
  - Trade-PnL permutation (`monte_carlo`) and IID bootstrap (`bootstrap`) are
    recorded as `quarantined`, with inference `invalid_quarantined` and no
    metrics. They can never satisfy a completion requirement.
  - Per-trade ratios are no longer annualized by sqrt(252).
  - Overlapping-window and daytrade-session pass rates are reported
    descriptively. `gate_passed` is never set from them.
  - Advanced validation through `rerun_with_validation` and validation-partition
    registry trials therefore fails closed.
- Version 1 records remain verifiable. `historical_status()` labels them
  invalid or superseded.
- The agent system prompt and the strategy-generate skill no longer request or
  interpret p-values or bootstrap intervals.

No Phase 1C replacement inference was implemented.

## D. Order routing

| Module | Disposition |
| --- | --- |
| `dhan/sdk.py`, `shoonya/sdk.py` | Paper-only local simulation. A non-paper config is refused before any other step. Order functions contain no transport. Local paper simulation is preserved. |
| `trading212/sdk.py` | `place_order` and `cancel_order` refuse before REST. `_request` is reached only through `GET` reads. No other mutating function exists. |
| `robinhood/mcp.py` | Generic remote operations expose reads only. The runner maps `submit_order`/`cancel_order` to curated WRITE tools, and MCP dispatch refuses them under any server name. |
| `tools/trading_connector_tool.py` | Calls `service.place_order`/`cancel_order`, which lock every profile except dhan/shoonya local paper. Profile overrides cannot reach live, and the tool exposes no profile override. |
| `tools/mcp.py` (bypass found) | Previously refused only when the server was identified as a broker. An aliased stdio broker with no URL could dispatch `place_equity_order`. Now, under the research lock, a curated WRITE/UNKNOWN name of any broker, or any order-mutation name, is refused regardless of identification (`live.registry.is_broker_mutation_name`). No curated READ matches. |

The modules that call `broker_write_blocked` share the production function
object. The lock reads no environment or file. The legacy simulation fixture
is limited to named test files and monkeypatch scope.

## E. Verification boundary

New evidence runs through `offline-run-fs.sh`, which provides:

- user, mount, network and PID namespaces;
- tmpfs covering `/mnt` (all Windows drives), the real home, `/run/WSL` and
  `/root`;
- read-only binds for the venv, interpreter and harness, and a read-write bind
  for the repository;
- execution as uid 1000 in a nested user namespace that cannot unmount the
  covers;
- an `env -i` environment scrub;
- pytest-socket.

A 28-check canary verifies the boundary. The original `offline-run.sh` is
unchanged as historical evidence.

Safeguard mutations remove each closure safeguard in a disposable worktree and
require the targeted tests to fail. Results for the final commit are in the
review package.

## Finding disposition

The two independent audit texts were not available in the working
environment. The disposition follows the enumerated findings in the
consolidated closure assignment.

| Finding | Disposition |
| --- | --- |
| Identity omits transitive decision code, declarations, configuration | Fixed (A) |
| Installer metadata vs executable change | Fixed: payload and METADATA bound, bookkeeping incidental (A) |
| approved_cohort_clock runtime injection | Fixed: clock rendered and signed, attribute ignored (A) |
| Unauthorized clock, scheduled exits, incompatible context | Refused before protected read (A) |
| Historical identity records | Preserved; v1 auditable, cannot authorize (A) |
| Legacy cohort=None outputs contaminating research | Fixed for ranking, freezing, export and validation (B) |
| Protected boundary depends on strict_dates | Fixed at loader registration (B) |
| Auxiliary paths: prompts, caches, exports | Audited; legacy memos retained without authority (B) |
| Drawdown omits initial capital | Fixed (C1) |
| Return series omits initial loss | Fixed (C2) |
| Sequential windows drop boundary returns | Fixed with compounding reconciliation (C3) |
| Fixed replay described as walk-forward | Relabelled (C) |
| Permutation significance, per-trade annualization, IID bootstrap, overlapping pass rates | Quarantined (C) |
| Flagged order-routing modules | Audited; one bypass fixed (D) |
| Legacy fixtures weakening production locks | Verified not to leak (D) |
| Offline boundary lacked filesystem isolation | Fixed in harness (E) |

## Remaining limitations and blockers

- No independent storage, credential or custody isolation was provisioned.
  Protected data access is prevented by application controls and the offline
  test boundary only. `/tmp` remains shared inside the test boundary.
- Environment differences from Codex:
  - `longbridge==4.3.3` is unavailable from the package index;
  - the `exchange-calendars` and `numpy` payload fingerprints differ;
  - 25 of 27 runtime fields match;
  - the lockfile was not changed.
- Advanced validation through the simulator now fails closed until Phase 1C
  supplies calibrated inference. Authorized validation runs only through
  custody, and its diagnostics are descriptive.
- Training fitness still optimizes descriptive window heuristics. They
  establish nothing statistically.
- Dormant Futu dual-size semantics remain a Phase 9 review item.
- A sufficiently privileged local operator can edit the research database.
  Independent checkpoint retention is still required.

## Final targeted closure checks

Final closure was assessed by the implementation agent, not by an
independent model.

1. **Protected-data acquisition.** Fixed in `7c15646`. Before this commit,
   `require_unprotected_request` returned early when a date was omitted, so
   the provider was called and only the returned rows were checked.
   - An omitted start is now unbounded in the past, and an omitted end is
     unbounded in the future.
   - Any request whose span could reach protected dates is refused before the
     provider call.
   - Unverifiable dates are refused.
   - A reversed range is checked over the span it names, and the loader's own
     validation then rejects it.
   - Row rejection after retrieval remains a second layer.
   - Remaining limit: a provider that returns more history than was requested
     (for example, one that downloads full history for a bounded request, or a
     local file that spans the window) is caught only after retrieval.
     Independent storage isolation is still required.
2. **Broker isolation.** Fixed in `7c15646`. Mutation-name classification was
   the only control for unidentified servers. Now, while the research lock
   holds:
   - an unidentified MCP server may dispatch only tools it declared with
     `readOnlyHint=True` at discovery;
   - undiscovered tools, unannotated tools, tools declared not read-only,
     curated broker writes and mutation-named tools fail closed;
   - identified brokers remain limited to curated reads.

   The read-only declaration is asserted by the server. A deceptive server
   that marks an unfamiliar mutation as read-only is not detected, so the
   research lock and the absence of broker credentials remain the governing
   controls. Generic MCP tools that do not declare themselves read-only are
   unavailable during research.
3. **Managed research integrity.** Fixed in `7c15646`.
   - The default training ranking and the export select only cohort-bound
     experiments and managed rows, even when no managed experiment exists.
   - `Registry.freeze_candidate` (the `validate_candidate freeze` CLI)
     requires a managed trial, as `candidate_identity.freeze_candidate`
     already did.
   - Validation requires a v2 frozen identity.
   - Optimizer feedback reads only the experiment's own managed results.
   - Legacy experiments stay readable by explicit id, flagged
     `managed=False`.
4. **Verification integrity.** Already satisfied; no change.
   - `legacy_broker_simulation` and `synthetic_dates_in_protected_window` are
     opt-in, limited to monkeypatch scope, and assert the production refusal
     before relaxing anything.
   - Native refusal tests never use them.
   - `test_research_lock_has_no_override_and_fixture_seams_do_not_leak`
     verifies that the lock has no override.
   - `offline-run-fs.sh` and its 28-check canary hide the Windows mounts, the
     real home and credentials, host processes and the network.

Fixtures that exercised legacy uncohorted experiments through the default
ranking now declare a synthetic managed cohort
(`autotrader/tests/managed_fixture.py`) or pass an explicit experiment id.
Synthetic read-only MCP fixture tools declare `readOnlyHint`. Twenty-four
safeguard mutations, including the four new ones (F1–F4), were all killed.
