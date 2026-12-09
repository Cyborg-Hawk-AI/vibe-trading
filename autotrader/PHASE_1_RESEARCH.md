# Phase 1 research protocol

The optimizer trains on one fixed chronological partition. Every trial is
recorded with its experiment, effective configuration, seed, parameters,
lineage, resolved interval, and input fingerprints. Independent validation
takes a previously frozen trial and an explicitly named offline snapshot.

| Partition | Inclusive start | Exclusive end | Workflow |
|---|---|---|---|
| Training | 2024-07-01 | 2025-09-01 | Evolution, diagnostics, winner attribution and optional LLM feedback |
| Validation | 2025-09-01 | 2026-02-01 | Explicit frozen-candidate evaluation |
| Historical holdout candidate | 2026-02-01 | 2026-07-01 | Manually controlled evaluation outside the optimizer |

Treat the historical holdout candidate as potentially exposed. Use experiment
and access records to determine whether a fresh prospective holdout is needed.

## Run an offline experiment

```sh
python -m autotrader.optimize_loop --offline --snapshot training --sleeves equities
python -m autotrader.validate_candidate freeze TRIAL_ID
python -m autotrader.validate_candidate validate CANDIDATE_ID --snapshot validation
```

Place the offline Parquet snapshots under `autotrader/state/data/`. Use
one file per symbol, a datetime index, and OHLCV columns. Use the bare
snapshot name for daily bars and an interval suffix such as `__5m` for
intraday bars. Keep the historical validation files under operator control.
The optimization summary exposes training trial IDs. For experiments
stored by the day-trading daemon, pass
`--registry autotrader/state/daytrade_registry.db` before the validation
subcommand. The candidate record references the fixed genome, effective
interval, training universe and config. Validation verifies the rendered
strategy fingerprint and checks all frozen symbols for usable observations.
Statistical method failures are recorded as failed validation attempts.

## Technical changelog and quantitative rationale

| File | Change and rationale |
|---|---|
| `.github/workflows/test.yml` | Run CI for PRs targeting the research branch so syntax, research regressions, and broader compatibility get checked before review. |
| `agent/backtest/runner.py` | Repair syntax and align strict loader symbols with the exclusive date slice. Reject fundamental and event enrichment in strict mode before data retrieval. This keeps unapproved availability assumptions out of strict backtests. |
| `autotrader/config.py` | Validate overrides, enforce the fixed chronological boundaries, and reject invalid friction, sizing or window settings. Reuse validation at the CLI, worker and simulator boundaries. |
| `autotrader/data.py` | Use strict dates for provider prefetch and apply the same partition and OHLCV rules at snapshot reads and simulation. Fingerprint the actual bounded frames, with bar counts and coverage per symbol and interval. |
| `autotrader/optimize_loop.py` | Remove legacy registry seeding and share the parent's restricted data and effective evaluation config with workers. Filter before applying the 5m length cap. Route diagnostics and attribution through the evaluated interval and training slice. Append every trial and its lineage. |
| `autotrader/simulator.py` | Require a declared partition and interval. Reject missing or insufficient observations. Compute training Sharpe after warmup from non-overlapping equity bar returns, with interval- and sleeve-specific annualization. Fail advanced validation if any required method fails. |
| `autotrader/strategy_space.py` | Replace end-of-session inference from observed future bars with a fixed, scheduled close cutoff. Use backward-looking features and apply configured risk caps after gene repair so proposal bounds cannot undo those caps. |
| `autotrader/checkin.py` | Build check-ins from current training results. Remove the mixed lessons ledger and automatic hypothesis evaluation from the feedback path. Keep LLM feedback and bounded proposals available. |
| `autotrader/registry.py` | Keep existing tables and add append-only experiments, trials and generation evidence, frozen candidate references, and partition-specific leaderboards. Successful validation rows require all configured advanced methods. |
| `autotrader/validate_candidate.py` | Add explicit freeze and validate commands. Record validation outcomes and input fingerprints without feeding them back to the optimizer or exporting promotion seeds. |
| `autotrader/daemon.py`, `autotrader/daytrade_daemon.py` | Use new training state files and remove automated champion, paper, ladder and promotion feedback. The intraday daemon no longer invokes mixed-evidence research, recent-tape ingestion, or ancillary deployment jobs in its training cycle. |
| `autotrader/paper_trader.py`, `autotrader/validation_ladder.py` | Give standalone paper and stress evaluation explicit bounds and intervals, keeping recent results outside named research partitions. |
| `autotrader/postmortem.py`, `autotrader/scripts/daily_replay.py` | Replace recent-data evolution with descriptive replay of fixed training genomes and stop exporting hindsight winners. Label training replay by the actual session. |
| `autotrader/scripts/ga_burst_runner.py`, `autotrader/scripts/start_overnight.py`, `autotrader/scripts/overnight_watchdog.sh` | Adapt the existing wrappers to the effective-config optimizer and the separate research state file. |
| `autotrader/tests/test_research_isolation.py`, `test_optimize_loop.py`, `test_simulator.py`, `test_live_track_daemon.py` | Cover boundaries, absent and short data, worker equivalence, Sharpe, legacy isolation, failed validation, promotion prevention, and future-data perturbations with synthetic files. |

## Limits and review decisions

- Dataset fingerprints identify the usable inputs to the experiment. Establish
  vendor, ingestion timestamp, adjustment policy, symbol-history provenance,
  survivorship controls, and adequate per-symbol coverage before treating real
  filings or price snapshots as decision-quality evidence. A missing interval
  or symbol can indicate historical provider retention limits. Backfill it from
  an approved source and record the evidence. Existing cached snapshots may
  contain revisions and their original vendor metadata may be unavailable.
- Intraday equity timestamps should be timezone-aware or naive New York
  exchange-local time. The regular-hours cutoff assumes a 16:00 local close.
  Normalize older UTC-naive exports before replay and audit actual market
  calendars, early closes, outages, gaps, and forced-close execution.
- Annualized Sharpe is a zero-risk-free, square-root scaling of net bar
  returns. Serial dependence, changing exposure and irregular sessions can
  make it optimistic. The rolling window pass rate is a fitness heuristic.
  Overlapping training windows do not supply independent evidence.
- Validation's Monte Carlo shuffles realized trade P&L. Bootstrap resamples
  bar returns independently. “Walk-forward” reports chronological segments
  of one frozen replay. Review block-based uncertainty, sample-size rules,
  and correction for strategy selection before using this for inference.
- Agree on candidate count, selection rule, validation rerun policy, data
  custody, and manual promotion authority before looking at validation
  results. The software records repeated evaluations. Operator access to
  snapshots and SQLite must be governed outside this process.
- Preserve historical seed exports, snapshots and registry rows for audit.
  Their eligibility for any separately operated live-facing pipeline requires
  explicit review. Legacy cloud burst merge handles the legacy tables only.
  Agree on a provenance-preserving import procedure before merging remote
  research experiments. No cloud jobs are needed for Phase 1.
- For fundamental data, collect timezone-aware dissemination timestamps for
  original filings and each amendment. Compare SEC acceptance and actual
  public dissemination. Where only a date is known, apply a conservative
  lag through the next tradable session and validate the provider's lag.
  Keep as-reported vintages separately from restated histories. Build TTM
  values only from quarters known as of the decision, with fiscal-period
  alignment, amended reports, cumulative-to-discrete conversions, and
  no duplicate quarters. Version and invalidate caches when sources, filing
  vintages, availability policy or TTM logic change. Test replay across
  same-day releases, after-hours releases, weekends, and revisions before
  loosening the restriction.
- External news stays disabled in research until historic publication and
  availability are verifiable. Use offline mode to reproduce stochastic
  evolutionary search from the recorded seed. Provider-generated LLM output
  can vary across runs even with unchanged inputs.

## Verification

Run commands from the repository root. Local verification used Python 3.12
and the project's development dependencies in a dedicated virtual environment.

```sh
AUTOTRADER_LLM_DISABLE=1 python -m pytest --disable-socket --allow-unix-socket \
  autotrader/tests agent/tests/test_execution_causality.py \
  agent/tests/test_backtest_runner_security.py agent/tests/test_validation.py \
  agent/tests/test_fundamentals_pit.py agent/tests/test_global_equity_engine.py \
  agent/tests/test_crypto_engine.py agent/tests/test_optimizer_causality.py \
  agent/tests/test_ohlc_validation.py tools/test_ci_env_var_gate.py -q --tb=short
python -m compileall -q agent autotrader
ruff check $(git diff --name-only research-validation-v2...HEAD -- '*.py')
bash -n autotrader/scripts/overnight_watchdog.sh
bash tools/ci_grep_gates.sh
git diff --check research-validation-v2...HEAD
```

The focused run returned **259 passed, 0 failed**. Syntax, targeted Ruff,
shell syntax, repository gates and whitespace passed.

On base `0fa0b5e`, `python -m compileall -q agent autotrader` failed
on `agent/backtest/runner.py:957`. The baseline command
`AUTOTRADER_LLM_DISABLE=1 python -m pytest autotrader/tests -q --tb=short`
returned **43 passed, 5 failed**. It hit the runner error and callers
without the required partition argument. At that revision, GitHub Actions
[stopped at syntax checking](https://github.com/Cyborg-Hawk-AI/vibe-trading/actions/runs/48224130040).
The preceding two runs also stopped at syntax checking. An earlier run
stopped in the autotrader suite and the preceding two stopped in the
broader test suite.

```sh
AUTOTRADER_LLM_DISABLE=1 python -m pytest --allow-unix-socket \
  --allow-hosts=127.0.0.1,::1 --ignore=agent/tests/e2e_backtest \
  --ignore=agent/tests/test_e2e_harness_v2.py --tb=short -q
```

The broader backend run returned **5,569 passed, 66 failed, 10 skipped**.
All 66 failing test IDs also failed on `0fa0b5e` when rerun with the same
options and `@/workspace/work/agent-failed-nodeids.txt` in place of suite
discovery. Failures included read-only default state paths and AkShare/MCP
integration differences. The initial network-restricted attempt allowed
`localhost` by hostname and produced **4,520 passed, 66 failed, 5 skipped,
1,054 setup errors** due to hostname resolution. The numeric loopback
rerun above resolved the setup errors.
