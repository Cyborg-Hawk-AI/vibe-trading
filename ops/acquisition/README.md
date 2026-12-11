# Phase 2A.0 batch acquisition: operator guide

Roles: **operator** (root on the acquisition host), **development-acquisition approver** (holds the Ed25519 key; not holdout custody), **developer/agent** (unprivileged, prepares proposals and processes published data). The agent never signs and never runs these as root.

## Trust chain
1. The operator fetches the release into a root-owned bare repository and checks the 40-hex commit from the approval package. Git verifies every object hash, so every script and module below is bound to that commit.
2. `stage0.sh`, extracted by root from that commit, builds `/opt/vibe-acq/releases/<commit>` from three sources:
   - the commit itself, via `git archive`;
   - python-build-standalone 20260825, verified against a pinned SHA-256;
   - wheels pinned in `worker-requirements.txt`, installed with `--require-hashes --no-deps --only-binary=:all:`.
   The result is root-owned and not writable by others. Root never executes developer-writable files.
3. `preflight.sh` provisions the `vibe-acq` worker and the loop-mounted store, then proves kernel egress enforcement (tests A–K). It writes a root-owned receipt to `/var/lib/vibe-acq/receipts/`. `run-batch.sh` refuses to run without a passing receipt that is fresh (under 7 days) and matches the release.
4. `approve-batch.sh` treats the proposal as untrusted data:
   - copies it without following links;
   - observes fixed-object identities (ETag, size, SHA-256) under worker confinement;
   - prints the full contract and requires `APPROVE <batch_id>`;
   - signs locally (root-only key) or offline;
   - installs the plan, root-owned, in `/etc/vibe-acq/batches/`.
5. `run-batch.sh` runs the worker under `IPAddressDeny=any` and allows only the signed destinations. The worker runs the batch, promotes it with no network, and root then publishes a read-only copy with `SHA256SUMS` to `/var/lib/vibe-acq/published/<batch>/`.

## Enforced per request (autotrader/acquisition_batch.py)
- **Signed binding per object:** endpoint/body, window, instruments, fields, identity, and byte/row caps.
- **Request shape:** a pinned IPv4 with TLS hostname verification, no DNS, no redirects, no retries inside a request, and a hard byte cap.
- **Before parsing:** `If-Match` with the strong ETag, then the exact Content-Length and SHA-256 are checked.
- **Parsing:** adapter parsers reject observations outside the signed scope.
- **Reservation:** every attempt is reserved and charged before dispatch, and only one attempt per batch can be in flight. Retries are bounded by `max_attempts_per_object`; request, byte, row and storage budgets, plus expiry, all fail closed.
- **Storage and resume:** raw bytes are content-addressed and immutable (0444), and duplicates are stored once. A resumed run never re-downloads completed objects.
- **Window limits:** batches must end by 2024-01-01 and never touch the protected window.

## Commands
```
sudo bash /root/stage0.sh <COMMIT> <STORE_MIB>
sudo bash /opt/vibe-acq/current/src/ops/acquisition/approve-batch.sh <proposal.json>
sudo bash /opt/vibe-acq/current/src/ops/acquisition/run-batch.sh <batch_id> [--allow-partial]
python -m autotrader.acquisition_processing --published /var/lib/vibe-acq/published/<batch> \
    --authority-key /var/lib/vibe-acq/approvals/<batch>/authority.pub.raw --out <dataset dir outside Git>
```
After a crash, the operator confirms the worker stopped and runs the worker `recover` command (`--batch-id`, `--worker-stopped`) under the same unit settings before rerunning.

## Review status
- 71178d7 through 96a946c: independently reviewed (Phase 2A consolidated independent review).
- a64d2d9, b9f62f6 (batch acquisition, processing, ops) the live market-data commits eac735f, 2d326fa the SEC batch and historical-tree commit c80d26a, the factor, crypto-bar and on-chain adapters with staged extracts, and the credentialed Alpaca, Databento and BEA adapters: reviewed by the implementation agent only. **Independent review pending.** The work is published as engineering infrastructure, not as approved research, and it confers no statistical qualification.
