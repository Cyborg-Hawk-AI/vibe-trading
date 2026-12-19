# Phase 1B Batch 4 · Scored cohorts and causal execution

## Cohort contract

A managed experiment has one sleeve, approved instrument session mapping and
interval. The configured universe is fixed before evaluation. The calendar,
training bounds and interval determine the complete bar grid before snapshot
observations are considered. The journal binds the cohort specification, grid
digest, manifest approval status and input fingerprints. Each trial carries the
cohort digest and scored bounds. Trial insertion checks those fields against the
experiment declaration.

The training range remains 2024-07-01 inclusive to 2025-09-01 exclusive. The
first 210 complete calendar bars, rounded up to the end of their session, are
reserved for causal indicators. The finite lookback floor covers the genome
search bounds and the existing warmup allowance. Smoothed indicators initialize
with that finite history. Training requires the entire grid for every declared
symbol, a minimum of 30 scored bars and enough scored bars for the configured
rolling window. Daytrade intervals also require at least 20 scored sessions.
These are computational floors. The cohort rejects gaps even when the dataset
manifest allows gaps. There is no 5-minute lookback cap or per-symbol trimming.

The engine initializes cash and positions at the common boundary. Lead-in
observations may initialize indicators but cannot create portfolio or strategy
position state, accumulate scored drawdown, execute orders, or contribute to
metrics or diagnostic attribution. Every observed scored bar remains in the
equity series, including flat periods. Rolling window and session changes use
the same starting cohort capital as denominator across candidates. Full-period
return and bar P&L for ranking Sharpe also use that capital.

Each interval gets an independent population, experiment and leaderboard. The
timeframe gene is fixed before proposals and intents are journaled. Multi-interval
summaries expose per-interval evidence. The registry's compatibility leaderboard
selects the latest experiment with trials for the sleeve. Shared exports also
contain the latest experiment board per interval. A historical experiment with
mixed intervals has no combined training ranking. Cycle-level score comparisons
and resulting global amendments are suppressed when a cycle has multiple
cohorts. Generation feedback stays within its experiment.

## Observation availability and exits

The scored grid distinguishes bar label, scheduled open and availability. Daily
OHLCV is modeled as available at session close. Intraday OHLCV becomes available
at the end of the full bar. A decision executes only at an open strictly after
the relevant completed bar's availability. For contiguous intraday bars this
skips the open that coincides with completion. Full-width bars are built
separately before and after session breaks. Calendar-defined closes and timezone
changes are resolved before simulation.

US equities on 5-minute and 15-minute daytrade intervals flatten at the open
of the last full bar of each session, including early closes. An unresolved
scheduled exit fails the evaluation. The strategy resets its holding state at the
scheduled exit, and daytrade equity signals from an earlier session cannot open a
new position. Daily, hourly, four-hour and 24/7 crypto cohorts can hold between
sessions. Partial final bars never supply fills or marks. A calendar session
with zero full bars is listed in the specification and supplies no observation
or executable event. A four-hour holding can therefore span an early-close
session for which no complete four-hour observation exists. No price is
fabricated. Missing expected bars fail the cohort before dispatch. No alternative
execution policy has been enabled.

The final observation is a mark. A position still open there is not converted
into an in-window realized trade or charged an artificial liquidation cost.
This permits prefix comparisons with the underlying portfolio state. Execution
artifacts can retain exact fill times, bar availability, cash, targets and
equity for independent checks. Legacy and paper simulation callers keep their
existing engine behavior.

The execution model assumes OHLCV available at the calendar completion time,
uses open-price fills with the existing simulation friction, and does not infer
vendor delivery delays, auction microstructure or market impact. The approval
register identifies externally approved datasets. The journal, calendar and
execution checks do not prove historical data availability. The protected-data
and Phase 9 routing restrictions remain active.

## Verification addendum

Session marked drawdown starts with the previous session close (or initial cash
for the first managed session). Rolling-window drawdown starts at that window's
first equity mark, the same mark that begins its return interval. Full-period
drawdown starts with initial cash. Observed insolvency counts as 100% drawdown.
These are mark-to-mark measures. Intrabar extremes and execution microstructure
are outside this evidence.

The managed execution policy exposes only positive observed opens to order
constraints, sizing, margin and slippage. US equities and unlevered crypto use
price-based sizing and static friction. The crypto funding and liquidation hooks
consume completed OHLCV only, at the modeled availability time. Unsupported
engines, venues and leverage fail closed. The strictly later-open policy and
last-complete-bar opening exits are versioned modeling assumptions. Latency and
fill calibration are deferred. For rolling-window intervals the minimum scored
grid must support the configured window in actual scoring bars plus its initial
mark. This is a computational floor.
