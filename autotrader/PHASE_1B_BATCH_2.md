# Phase 1B Batch 2 research journal

Batch 2 adds a local SQLite journal and retains the existing registry tables.
It does not change the temporary Batch 1 restrictions on broker routing and
protected data access. Use only synthetic fixtures or approved training data.

## Event and transaction model

The `research_journal` table has a database-wide sequence, optional experiment
and attempt IDs, event kind, nanosecond wall-clock time, canonical JSON payload,
previous SHA-256 and event SHA-256. The sequence defines ordering. Writer
transactions begin with `BEGIN IMMEDIATE` to serialize allocation of the next
sequence and parent hash. A successful or failed simulator result and its
terminal event commit together with the legacy-compatible trial projection.
The terminal event includes the result digest. No older rows are rewritten.
Existing non-journaled history remains outside journal accounting.

| Event | Meaning |
|---|---|
| `experiment_started`, `experiment_inputs` | Effective experiment declaration and later fingerprint of loaded inputs. A startup failure can end the experiment without dispatching an attempt. |
| `generation_prepared`, `proposal` | Each offered genome slot, including elite carryovers, with its origin, hypothesis ID and selection flag. Unselected proposals have no evaluation intent. The raw redacted LLM reply retains malformed or unused suggestions for review. |
| `intent` | A unique attempt ID and its hypothesis, proposal, interval, sleeve, generation and optional `retry_of` reference. The batch commits before submitting workers. |
| `dispatch_requested`, `submitted` | The dispatch request is committed before calling the evaluator. Submission confirmation records the parent requesting inline execution or the executor accepting a submission. Neither event proves a worker completed. Losing the writer between these events is ambiguous. |
| `outcome` | Exactly one terminal state. A completed simulator result creates a trial projection, including a failed result. An infrastructure failure may have no trial. Dispatched unresolved attempts become interrupted. Undispatched unresolved attempts become abandoned. |
| `experiment_finished` | Completed, failed or interrupted. Completion requires every intent to have an outcome. |
| `llm_response` | Redacted model-visible prompt and raw response text, requested model, actual provider route, and generation settings. Daemon-wide check-ins reference the experiments from the cycle. |

Hypothesis identity hashes sleeve, resolved interval, and canonical genome,
including normalization of numerically equivalent integral alleles. An
attempt has its own ID even for an identical hypothesis. Retry intents have
new IDs and reference the earlier failed, interrupted or abandoned attempt.
The retry API requires matching effective evaluation config and dataset
fingerprint metadata. It does not automatically restart workers or consume
an access budget.

Accounting reports proposal slots, newly generated proposal slots, distinct
hypotheses, intents, dispatch requests, confirmed submissions, simulator
results, statuses, retries, and unresolved intents separately. A failed
submission is a terminal attempt failure and does not count as a completed
simulator result. These counts are operational evidence. They are not
independent hypothesis counts for statistical inference.

## Crash recovery and checkpoints

The parent persists futures as they become available and restores population
slot order for scoring. The pool explicitly uses `spawn` so the worker cannot
inherit the parent's SQLite connection, transaction, threads, or file
descriptors through `fork`. This removes the Python 3.12 threaded-fork warning
seen on the previous default path. Startup and serialization can cost more.
A worker result that never reached the writer cannot be reconstructed from
the journal.

After verifying that the original writer and its workers have stopped, recover
a crashed experiment explicitly. Recovery marks pending intents in sequence
order and appends a terminal experiment event in one transaction. It is safe
to repeat for an already finalized experiment.

```sh
python -m autotrader.journal --registry path/to/registry.db recover EXPERIMENT_ID --writer-stopped
python -m autotrader.journal --registry path/to/registry.db export events.json checkpoint.json
python -m autotrader.journal verify events.json checkpoint.json
```

Export uses a consistent read snapshot and checks the digests of trial rows
referenced by events. The checkpoint file contains the version, event count
and chain head. Send the checkpoint through an independent audit channel or
store it in independently controlled storage. Anyone with the complete event
export and that independently retained checkpoint can verify both sequence and
content. A privileged writer who can replace the database and all checkpoints
can fabricate a new chain. The checkpoint provides tamper evidence, no
external signature or archive custody by itself.

The LLM journal stores text, not HTTP headers, transport envelopes, credentials,
or provider SDK state. Known API keys and common secret forms are redacted.
Text redaction cannot identify every novel or transformed secret. Keep secrets
out of research prompts and apply restricted access to checkpoint exports.
The shared training export does not contain journal prompts or replies.

## Verification addendum

Journal-managed experiments are identified by their committed start event.
The legacy trial writer is available only for historical experiments with no
start event. Existing rows are preserved. Rankings, candidate reads and
freezes, training totals, and journal and shared exports check managed
projections in the same database snapshot as the read. They compare
experiment identity and configuration, input fingerprints, ranking scores,
trial identity, generation, proposal origin, parent lineage, and result
content with canonical evidence. Pre-addendum generation summaries without
corresponding journal events remain local audit records and are omitted
from shared generation summaries.

Retries require complete effective evaluation configuration, a committed
input event, and coverage fingerprints for every requested symbol in the
evaluated interval. Missing or changed context cannot establish a retry.
The external checkpoint remains the independent trust anchor for the
journal itself. Projection verification scans managed history before ranking
so corrupted rows cannot hide outside a top-N query.

The integrated Phase 1B regression backlog retains all 78 intentional
legacy broker-policy conflicts and three pre-existing failures from the
affected suites, with their original node IDs and classifications.
