# Founder provisioning runbook: Phase 2A acquisition

**Who:** Jacqueline Pezan, personally, in a trusted WSL Ubuntu terminal, as yourself (not root).

- Type the sudo password only at the terminal's own `[sudo]` prompt. No agent requests, reads or
  handles it.
- Each `APPROVE <batch>` is your own authorization. An agent cannot type it.

**Cost:** **$0 cash.** Databento uses existing credits only (founder authorization 2026-12-14: ≤ $125; plan quoted at $56.34, session cap $60).

## 1. Authorizations given by running this
| # | Authorization | How it is given |
|---|---|---|
| A1 | Root provisioning of the confined acquisition host | sudo password, once |
| A2 | Development-acquisition signing key created on this host (root-only) | type `LOCAL` at the first approval (or `OFFLINE` to sign elsewhere: stronger) |
| A3 | One signed permit per batch | type `APPROVE <batch_id>` after reading the printed contract |
| A4 | Acceptance of Alpaca's conditional licence for your own internal research (its agreement could not be read) | approving the two Alpaca batches; skip them to decline |
| A5 | Optional: SEC contact for the SEC User-Agent | typed at the session's first prompt (blank skips SEC) |
| A6 | Databento credit check: the remaining credit read at databento.com → Billing | typed at the session's second prompt; the cap ($60) may never exceed it (blank skips Databento) |

Authorized providers, in run order: Treasury, BLS, BEA, (SEC if A5), FairOnChain, Alpaca stocks, Alpaca
crypto, Databento (A6). Not authorized: French factors (no licence), Kraken continuous recording.
Alpaca and Databento data are founder-only internal research until each provider confirms wider rights.

## 2. What the session changes on this machine (security implications)
| Item | Path | Privilege |
|---|---|---|
| Root-owned pinned release (Python 3.12 runtime, hash-pinned wheels) | `/opt/vibe-acq/` | root |
| System user `vibe-acq` (no login, no home) | `/etc/passwd` | root |
| 48 GiB loop-mounted raw store (`nodev,nosuid,noexec`), receipts, published batches | `/var/lib/vibe-acq/` | root; published is world-readable, read-only |
| Worker policy, signed plans, root-only API keys (0600) | `/etc/vibe-acq/` | root |
| Ed25519 approver key | `/root/vibe-dev-acq-signing/` (0700) | root only |

How this is contained:
- Workers run in transient systemd units: `IPAddressDeny=any` plus only the signed destination IPs,
  `ProtectSystem=strict`, no home access.
- API keys reach requests only at run time and never appear in permits, data or logs.
- **Residual risk:** anyone with root on this host can sign permits with the `LOCAL` key. Use
  `OFFLINE` signing if that is unacceptable.

Downloads, as caps (the actual volume is smaller):
- Treasury: 1 MB
- BLS: 34 MB
- BEA: 0.4 GB
- FairOnChain: 4.1 GB
- Alpaca crypto: 0.8 GB
- Alpaca stocks: 13.8 GB

Disk needed: about 59 GiB free (48 GiB store + datasets); 950 GiB is available. Wall time is several hours, mostly Alpaca stocks
(1,650 objects at ≥ 0.5 s each, plus retries).

## 3. Commands
```
cd ~/projects/vibe-trading-phase2a
git fetch origin && git switch research-validation-v2 && git pull --ff-only origin research-validation-v2
git log -1 --format=%H          # expect the published checkpoint SHA (or a later research-validation-v2 commit)
git status --short              # expect no output
INCLUDE_CONDITIONAL=databento bash ops/acquisition/operator-session.sh
```

Expected output, in order. Any `FAIL` or error stops the session before anything is signed.
1. `release <40-hex>`, then `free: /var/lib … GiB, home … GiB`.
2. `[sudo] password for jacki:` (you type it).
3. `release <sha> runtime digest <hex>`, then preflight lines `PASS …` for every check, then
   `== preflight pass; receipt …`, then `preflight pass; runtime 3.12.x adapters N`.
4. `stored alpaca`, `stored bea`, `stored databento` (root-only copies). Then a provider JSON in which
   Alpaca `historical_sip_bars: 200` and BEA `nipa_available: true`.
5. One proposal path per eligible batch, then `eligible, in order: …`.
6. For each batch:
   - `================ approve <batch>`;
   - the contract summary and `permit sha256 <hex>`;
   - the prompt `Type exactly 'APPROVE <batch>'` (first time only: `LOCAL`/`OFFLINE`);
   - `================ run <batch>`, then `Published /var/lib/vibe-acq/published/<batch>`.
7. `Approved: … Not approved: … Failed: …`.
8. Integration lines `== <batch>`, then a commit and non-force push of the coverage report (metadata
   only).

## 4. Verification after the session
```
ls /var/lib/vibe-acq/published/                                   # one directory per published batch
for d in /var/lib/vibe-acq/published/*/; do (cd "$d" && sha256sum -c --quiet SHA256SUMS && echo "OK $d"); done
sudo cat /var/lib/vibe-acq/receipts/latest.json | head -5         # "status": "pass", release = checkpoint SHA
git -C ~/projects/vibe-trading-phase2a log -1 --oneline           # coverage-report commit, pushed
```

## 5. Databento (authorized; credits only)
Included by the command above. At the prompt, type the remaining credit shown at databento.com → Billing.
The builder refuses a cap above it; each object is priced by Databento's `metadata.get_cost` and attempted once.
Plan: quarterly XNAS instrument definitions, monthly XNAS bbo-1m cohort samples (venue quotes, not NBBO),
XNAS/XNYS/ARCX daily bars for all symbols 2018-05..2023. Licence remains conditional (terms page 404).

## 6. Rollback
| Situation | Action |
|---|---|
| Do not want a batch | type anything except `APPROVE <batch>`: nothing is signed |
| Stop a running batch | Ctrl-C. Rerunning the session resumes within the signed retry budget; completed objects are not re-downloaded |
| Revoke provider keys from the worker | `sudo rm -f /etc/vibe-acq/credentials/*`. Rotate the keys at the provider if exposure is suspected |
| Withdraw an approval before it runs | `sudo rm /etc/vibe-acq/batches/<batch>.json` (batch ids are single-use) |
| Stop using integrated data | `mv autotrader/state/data/historical ~/historical-withdrawn-$(date +%F)` (working copy; rebuild by re-integrating) |
| Remove the whole host setup (**destroys acquired raw evidence**; only if abandoning) | `sudo umount /var/lib/vibe-acq/store; sudo rm -rf /opt/vibe-acq /etc/vibe-acq /var/lib/vibe-acq /root/vibe-dev-acq-signing; sudo userdel vibe-acq` |
| Return the repository to its previous branch | `git switch phase2a-batch-acquisition` (kept intact) |

## 7. After the session (no further founder action)
`bash ops/acquisition/post-acquisition.sh` runs as you or as the agent. It:
- integrates every published batch (idempotent);
- regenerates the measured status;
- freezes one Class C development snapshot per category;
- runs the targeted tests;
- pushes metadata only.

It never signs, never runs as root and grants no qualification.
