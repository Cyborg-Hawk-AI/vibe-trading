# Batch 6 · Frozen executable identity and external validation custody

## Frozen candidate contract

A managed training experiment records its runtime identity at creation. A spawn
worker compares installed executable bytes against that record before evaluating.
The runtime fingerprint covers the Python executable, first-party backtest and
research engine source, installed scoring dependency files and the selected
system timezone rules. It does not cover the host kernel or all transitive native
system libraries. Runtime identity is conservative. Even changes in a covered
but unused engine module invalidate exact identity.

`python -m autotrader.candidate_identity --registry PATH --trial ID --output FILE`
exports a version 1 object with `identity` and its canonical JSON `sha256`.
The identity includes the exact rendered executable verified against the
successful training result, execution runtime, effective configuration, costs,
cohort, execution policy, dataset and externally preapproved manifest digests.
It contains the originating experiment, attempt, lineage, outcome evidence,
and training result reference. The executable can accept a validation session
clock approved by the custodian. That changes the evaluation context, not the
frozen bytes. Exact replay requires original configuration, dataset, cohort
and runtime. A validation approval authorizes a distinct evaluation with a
declared grid. Trials predating the runtime-recorded executable cannot be
upgraded by rerendering. Historical rows and their diagnostic freeze API remain
available within their prior scope.

## External ownership and release

The research workspace has no path to protected payloads or private validation
outcomes. The intended deployment is a separately operated custodian account
or machine with the private payload mount, fixed trusted key configuration,
and durable authorization ledger. Its operators independently retain candidate
digests and verification evidence and control the Ed25519 approval signing key.
Researchers receive neither the signing key nor access to the custodian ledger
or payload mount. An independently operated signer and restricted custodian
storage are prerequisites for a real release. Running the CLI with a locally
chosen key and a locally editable database does not establish independent
custody. No external real-data service or credentials were provisioned here.

Custodian CLI: `python -m autotrader.validation_custody --public-key KEY
--database LEDGER --protected-dir PRIVATE --training-evidence-dir TRAIN REQUEST`.
The public key is a raw 32-byte Ed25519 key provisioned by the custodian. It is
fixed in trusted service configuration, alongside the single authoritative
SQLite ledger and roots. The CLI is run on the custodian host by its operator.
It is not a research CLI for finding or fetching protected files. Use an
isolated, access-controlled directory for the ledger and temporary work. Keep
the ledger and its backups with the custodian so the attempt budget cannot be
restored to an earlier state by researchers. This protocol requires one shared
authoritative ledger for all workers serving a protocol.

Each approval is a JSON envelope with exact fields `payload` and `signature`.
The signature is lower- or upper-case hex Ed25519 over UTF-8 canonical JSON
using sorted keys, no insignificant whitespace and unescaped Unicode.
All payloads carry `version: 1`, `kind`, and a timezone-aware `expires_at`.

| Kind | Additional payload fields |
| --- | --- |
| `validation_protocol` | `protocol_id`, positive `attempt_limit`, `lead_start`, `scored_start`, `scored_end`, `interval`, and exact `symbols`. Dates use ISO calendar dates. Scoring is inside the fixed validation partition and the signed lead-in ends at the scored session start. |
| `candidate_approval` | `candidate_sha256` and `protocol_id`. Obtain this record from the independent reviewer after retaining the verified identity. |
| `validation_release` | `protocol_sha256`, `candidate_sha256`, safe `dataset_id`, exact `dataset_sha256` and single-use `release_id`. |
| `holdout_seal` | `dataset_id`, `dataset_sha256`, `start`, `end`. This supports inventory attestation only and cannot admit a validation attempt. The historical holdout remains potentially exposed diagnostic evidence. |
| `paper_blackouts` | `ranges`, a list of inclusive-start, exclusive-end ISO date pairs. The supported paper entry points check these alongside historical restrictions and the full indicator lead-in. |

A request contains the three validation approvals and the `candidate` object.
Before any private file open, digest or row read, the service commits a
`reserved` event under an immediate transaction. The transaction binds the
protocol digest to its ID, counts granted attempts and enforces single-use
release IDs. Denied and replayed attempts are journaled. Failed access and
interrupted grants consume budget. An external operator can reconcile a known
stopped worker using `--recover ATTEMPT --writer-stopped`; recovery cannot
refund access. The service returns only the attempt ID and coarse status.
Validation metrics are retained inside custody and never enter the training
registry, optimiser, proposal prompts or shared ranking exports.

The private payload is an immutable `DATASET_ID.json` file under the
custodian's configured root. Its exact bytes are signed by digest before
release. The object maps approved symbols to timestamp arrays and parallel
rows of `[open, high, low, close, volume]`. Pre-release provenance review and
format preparation occur in custody. The authorized worker validates its full
calendar grid, lead-in, OHLCV and symbol coverage before evaluating. Scope
cannot extend into the historical holdout. There is no research-side path
resolution or payload transfer.

For supported paper entry points, provision the signed blackout record and
trusted raw public key through `AUTOTRADER_PAPER_BLACKOUT_RECORD` and
`AUTOTRADER_PAPER_BLACKOUT_PUBLIC_KEY` in externally controlled runtime
configuration when a prospective holdout is sealed. Do not rely on those
settings to control data custody. Prospective holdout payloads must remain in
external storage without a release path to research. This batch adds no
prospective holdout evaluation policy. The Phase 9 routing lock remains in force.

## Verification addendum

Validation protocols, candidate approvals and releases use authorization version 2.
Candidate approvals carry both the protocol ID and the exact signed protocol
payload SHA-256. The candidate and release must match that digest. Version 1
validation authorizations require fresh authority approval. Holdout seals and
paper blackouts retain their original version. An exact, unexpired holdout seal
can be checked repeatedly. Any change to its signed payload, including its
expiry or either date, is a conflict. There is no automatic renewal pathway.
An independent authority and custodian must approve a future renewal protocol
before any replacement is supported. The original ledger commitment is retained.

The private custody ledger's sibling `<ledger>.private-evidence` holds durable
gzip objects. A completed attempt binds the signed approvals, frozen candidate
digest, attempt ID, exact released dataset digest, and the full Batch 5
execution ledger. Custody rereads and reconstructs the object before accepting
completion. Failed writes leave the grant consumed. Private references and
metrics remain inside custody. Only the coarse receipt leaves the process.

The supervisor must pin a trusted external public key, authoritative ledger,
immutable private payload volume, and measured runtime on the custodian host.
The isolated subprocess tests use synthetic payloads and a test-only issuer.
They demonstrate ordering and interface behavior. Real independent operation
requires separate account or machine ownership and custody of the key, ledger,
payloads and execution environment.
