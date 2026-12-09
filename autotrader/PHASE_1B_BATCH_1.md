# Phase 1B Batch 1

This branch disables repository broker mutations during research and stages
a temporary protected-data boundary. Phase 1A remains at
`9543ff66d885c42fc18223c843fe73fa769a736c`. Diagnostics do not supply trading
authorization. A future Phase 9 process must independently authorize an exact
frozen candidate and its validation evidence. This branch has no operator
toggle for enabling broker writes.

## Order-entry audit

| Entry point | Batch 1 status |
|---|---|
| `autotrader.live_connector.LiveConnector` and standalone `live_status` | The router refuses before reading paper state, loading a broker SDK, looking up a credential, or calling a broker. It retains the public signatures and local refusal audit. The former Alpaca and CCXT submission bodies were removed. |
| `autotrader.paper_trader` and `autotrader/live_connector.py` verdict consumers | A paper verdict remains diagnostic. Neither an editable file nor the caller's gate flag establishes live eligibility. |
| `agent/src/tools/trading_connector_tool.py`, agent/API tool registries and MCP server exports | Repository-native place/cancel dispatch reaches `trading/service.py`, which blocks before SDK module or broker config resolution. Built-in profile selection is metadata-only. The local Dhan and Shoonya simulators can still return synthetic fills without loading credentials. |
| Public direct SDK functions | Alpaca, Binance, Futu, Longbridge, OKX, Tiger and Trading 212 entry points refuse before resolving connector configuration, including when called directly or with a paper broker profile. Dhan and Shoonya order and cancel functions are local simulations, with a non-paper guard. IBKR Local exposes reads only. |
| Direct SDK mandate gate and known broker MCP | The SDK order gate and `LiveOrderGuardTool` refuse before mandate or quote/account resolution. The raw MCP adapter blocks unclassified and write operations for recognized broker names or hosts, including URL aliases. It permits curated reads. An MCP annotation cannot exempt a known broker write from this lock. |
| Alpaca TAP and shared trading TAP helper | The trading forwarder refuses non-read methods and rejects attempts to override routing headers before resolving TAP credentials. Read forwarding remains available. |
| Live runner and emergency sweep | API start and direct scheduler/tick entry points block. The sweep refuses both cancellations and closing orders before invoking its injected broker callbacks. Existing broker positions and resting orders require handling outside the research workspace. |
| Livetrader and TradingAgents | The repository's Livetrader arena/hunter paths are simulations. The TradingAgents advisory flow does not call a repository order submitter. Neither is a new source of authorization. |

Read-only broker tools and existing external services remain separate
operational paths. The lock does not control modified code, arbitrary Python,
generic shell/HTTP utilities, unrecognized external MCP broker wrappers,
or separately running builds. Keep credentials and live network permissions
out of research environments.

## Protected datasets and exports

- Validation and the potentially exposed historical diagnostic interval are
  blocked from September 1, 2025 inclusive to July 1, 2026 exclusive.
  The validator and simulator refuse protected evaluations. The paper
  preflight rejects an overlapping fetch window, including its padding.
- The Autotrader snapshot and tape readers check physical Parquet timestamp
  statistics before reading rows. A mixed or unverifiable row group is
  rejected rather than filtered after reading. Original files remain in
  place. An authorized, separately prepared training-only file is necessary
  when an old file cannot pass this check. Parquet footer checks assume
  trusted file metadata and a correct timestamp convention.
- Strict research provider requests reject protected ranges before dispatch,
  convert the exclusive upper bound to the loaders' inclusive calendar-date
  contract, and disallow fallback to the unbounded generic local data loader.
  They still apply the requested exclusive slice to returned observations.
  Providers may internally fetch or cache larger responses. Predeclared
  manifests, custody, validation attempt journals, budgets and prospective
  holdout releases are left to later authorized batches.
- Shared registry JSON exports contain Phase 1 training rankings and training
  generation summaries. The `leaderboards` key is retained as an alias for
  the training rankings. Raw artifact paths, validation rankings, legacy
  rankings and free-form memos are omitted. Existing audit queries and stored
  database rows are preserved. Restrict access to the database and any
  previously generated exports at the storage layer.
- The legacy AWS burst push, launch and raw registry import paths are suspended
  because they can transfer ungoverned data or use earlier staged code. The
  legacy script template no longer uploads a raw registry. No remote work is
  needed in Batch 1. Generic agent backtests and external file tools are not
  a protected dataset store. A custodian must keep protected files outside
  their readable roots.

Batch 2 remains pending. This commit does not add an attempt ID journal,
modify a return-series definition, run an optimization experiment against
market data, or introduce statistical calibration.

## Operational controls for the research environment

- Use an isolated identity with no broker credentials, TAP keys, OAuth caches,
  trading-profile secrets, or broker SDK sessions. Keep operator credential
  stores and trading tools outside the research process's mounts and service
  identity. Restrict broker and generic proxy egress at the environment level.
- Keep validation and diagnostic datasets in custodian-controlled storage.
  Research jobs receive approved training shards only. Never mount a mixed
  archive, protected cache, or raw protected-data bucket in the research
  environment. The temporary date and footer checks complement storage ACLs.
- Quarantine historical export copies in restricted audit storage. Inventory
  local exports, mirrors, backups and shared artifacts. Republish training-only
  exports using the locked build, and remove access to the historical copies
  from training readers while preserving the original records.
- Inventory separately running processes and installed builds, including
  workers, schedulers, containers, agents and broker sidecars. Stop or isolate
  any legacy research process with live connectivity before relying on this
  branch. Handle existing orders through separately authorized operational
  controls. This code cannot revoke an external session or cancel orders from
  an earlier build.
