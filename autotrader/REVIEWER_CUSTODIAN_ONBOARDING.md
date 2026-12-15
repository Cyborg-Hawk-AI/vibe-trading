# Independent reviewer and holdout custodian onboarding (Phase 1C.4, Phase 1C.5, Phase 3 holdout)

This is a standalone guide for the person, or two people, the founder asks to act as the
**independent reviewer** and the **holdout custodian**. Claude prepared it.

Claude cannot do any of the following:
- sign;
- choose seeds;
- attest independence;
- hold keys;
- approve or reject anything.

The founder cannot do these on your behalf either. Nobody else ever sees your private keys, your
seeds or your decisions before you publish them.

## 1. Can one person hold both roles?

**Yes. The registered rules allow it, but do not require it.**

| Role | Defined in | Who is eligible |
|---|---|---|
| Reviewer | `research_dev/phase1c4/final/APPROVAL_PACKAGE.md` (Reviewer eligibility), applied equally to Phase 1C.5 | A human who did not design, implement, run or direct the Phase 1C.4/1C.5 methods or code. This excludes Claude, Codex, the founder and anyone who edited `research_dev/phase1c4` or `phase1c5`. |
| Custodian | `PHASE_3_ALPHA_DISCOVERY_SPEC.md` §12 | A natural person other than the founder, Yaz or any development agent, with no economic interest in a candidate passing. They need their own host or account that no agent can reach, and their own Ed25519 key. |

Neither rule excludes the other role. One person may hold both if they meet **both** sets of
conditions.

The founder should still weigh the trade-off before deciding:
- **One person:** fewer people need onboarding.
- **Two people:** no single person controls both the confirmation seeds and the prospective holdout.

The roles use **separate keys** in either case. This is required: the formats differ (OpenSSH
signatures and a raw Ed25519 custody key), and it keeps a compromise of one key contained.

## 2. Responsibilities and expected knowledge

### Reviewer

- **Responsibilities:**
  - Read the two frozen protocols, `research_dev/phase1c4/final/PROTOCOL.md` and
    `research_dev/phase1c5/final/PROTOCOL.md`, and the code they name.
  - Run the test suites.
  - Approve, amend or reject.
  - Generate and commit two secret seeds.
  - Reveal the seeds only after the lock commit exists.
  - After the runs, re-run the assessors and record a signed qualification decision per claim.
- **Knowledge:**
  - reads Python and numpy;
  - is comfortable with Monte Carlo size, coverage and power;
  - understands Clopper-Pearson bounds, HAC and long-run variance, and FDR/FWER;
  - uses git and an SSH key.
- **Time:** about 4–8 hours of review, plus two short signing sessions of about 15 minutes each.

### Custodian

- **Responsibilities:**
  - Run a separate machine or account.
  - Generate and keep the custody key.
  - Collect a prospective holdout dataset after designation.
  - Seal it by signed digest.
  - Store it where no development party can read it.
  - Release one evaluation per registered candidate through `autotrader/validation_custody.py`.
    It returns receipts only.
- **Knowledge:**
  - basic Linux shell;
  - Python virtual environments;
  - file permissions;
  - care with keys and backups.

  No statistics are needed.
- **Time:** about 1 hour of setup. Collection then runs on a schedule the founder and custodian
  agree. Releases happen only when a candidate is registered.

## 3. Security precautions (both roles)

### Key handling

- Generate keys on **your own** machine only.
- Protect every private key with a passphrase.
- Never paste a private key, passphrase, seed or salt into chat, email, an issue, a commit or any
  AI tool.
- Send only `.pub` / `.pub.hex` files and signed `.json` + `.sig` records.
- Keep an offline backup of each private key, for example on an encrypted USB drive. A lost key
  means re-designation.

### Your seed file

- The seed file (`~/vt-seeds/*.json`, mode 600) stays on your machine until the reveal step.
- After the reveal, its contents become public by design.

### Verify before signing

- Before signing anything, check that you are on the commit the founder named:
  `git rev-parse HEAD`.
- Check that the digests the tool prints match the table in section 4.
- If anything differs, stop and do not sign.

### If you are pressured

If anyone, including the founder, asks you to:
- sign without reviewing;
- reveal a seed early;
- change a decision;
- open the holdout for a non-registered candidate;

**decline**, and record that in your review notes.

## 4. What you are approving (Phase 1C.5 revised to `1C.5-final.2` by the independent model-risk remediation `a1c979e`; confirm against the founder's message)

| Item | Phase 1C.4 | Phase 1C.5 |
|---|---|---|
| Protocol SHA-256 | `a8ffe2ed396fd4d3c869ef2948c42a0ff3bd68f9d8c67249e3d09d70d06b350a` | `ae6ada1184a0085406cf864336ff49d84d5c034b426cc0de263ced3d7bedee6c` |
| Implementation digest | `4d1d0a5f303af7482806c9797b1e5ceca709a11850976504353e562a23140d1a` | `87933dbf5a1487bfb45b672683af92e7daa85fafb14d01e234a3c9586a149bfc` |
| Matrix digest | `479155b592bd01916da5aadd3451330b15037c843fd39c16e2190bb0935fba61` | `b8ac49cb42f822d7c275f03d35621c904218c06bfb73f8cd1759b652c1dfb52a` |
| Work | 380 cells, 72.2M trials | 86 cells, 43.8M replications |
| Proposed budget (founder signs) | 4,200 CPU-s, 512 MiB, 100 MiB, 3 workers, $0 | 9,000 CPU-s, 1,536 MiB, 50 MiB, 3 workers, $0 |
| Signature namespace | `vibe-trading-1c4` | `vibe-trading-1c5` |
| Signed output directory | (not bound) | `/home/jacki/projects/astrid-research/confirmations/1c5-run` (its SHA-256 is bound into the budget) |

Any earlier 1C.5 approval (version `final.1`, protocol `4ed4b8b1…`) is void: the remediation changed the executable and protocol, which needs fresh signatures and a fresh lock.

Read first:
- `research_dev/phase1c4/final/APPROVAL_PACKAGE.md`, which covers the risks you are asked to accept;
- both `PROTOCOL.md` files;
- `research_dev/phase1c5/results/evaluation.json`, the development evidence behind each 1C.5 claim.

## 5. Setup (reviewer; Linux or WSL, OpenSSH ≥ 8.2, git, and uv)

You need read access to the private repository `Cyborg-Hawk-AI/vibe-trading`. The founder
grants it.

```bash
git clone https://github.com/Cyborg-Hawk-AI/vibe-trading && cd vibe-trading
git checkout <COMMIT-NAMED-BY-THE-FOUNDER>        # a commit on research-validation-v2
uv venv -p 3.12.14 .venv
uv pip install -p .venv/bin/python -r autotrader/requirements.txt numpy==2.2.6 scipy==1.18.1
export PYTHONPATH=$PWD OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
.venv/bin/python -m pytest -q autotrader/research_dev/phase1c4/final/tests   # expect 48 passed
.venv/bin/python -m pytest -q autotrader/research_dev/phase1c5/final/tests   # expect 12 passed
.venv/bin/python -m autotrader.research_dev.phase1c4.final.authorization digests
.venv/bin/python -m autotrader.research_dev.phase1c5.final.authorization digests
# both outputs must equal section 4

ssh-keygen -t ed25519 -f ~/.ssh/vt_reviewer -C reviewer@<your-domain>   # set a passphrase
ssh-keygen -l -E sha256 -f ~/.ssh/vt_reviewer.pub                       # tell the founder this fingerprint
```

Send `~/.ssh/vt_reviewer.pub` to the founder. You can also publish it on your GitHub account, and
the founder compares the fingerprint by phone or video.

## 6. Setup (custodian; a separate machine or account no agent can reach)

```bash
python3 -m venv ~/custody-venv && ~/custody-venv/bin/pip install "cryptography>=42"
# get ONLY the standalone tool (about 100 lines; read it in full first):
#   tools/custodian/custodian_tool.py from the named commit, by any channel
~/custody-venv/bin/python custodian_tool.py keygen --dir ~/custody-key   # asks for a new passphrase
```

Expected output:
- `public key (register this): <64 hex characters>`;
- `public key fingerprint sha256: <64 hex characters>`.

Send `~/custody-key/custodian_ed25519.pub.hex` to the founder and confirm the fingerprint by voice.
`custodian_ed25519.pem` never leaves this machine.

## 7. Consolidated signing sessions

The minimum is two pre-run sessions and one decision session.

The founder (owner) uses their own key `~/.ssh/vt_owner` throughout. The `sign` helpers write each
record and sign it with the **caller's** key only.

Set these once per shell:

```bash
P4="python -m autotrader.research_dev.phase1c4.final.sign"
P5="python -m autotrader.research_dev.phase1c5.final.sign"
```

### Session 1: pre-lock (after the reviewer's public key reaches the founder)

**Founder** (in their checkout of the named commit):

```bash
$P4 owner-designate --key ~/.ssh/vt_owner --owner-principal owner@vibe-trading \
    --reviewer-principal <reviewer-principal> --reviewer-name "<Reviewer Name>" \
    --reviewer-github <login-or-none> --reviewer-pubkey vt_reviewer.pub --exclude yaz
$P5 owner-designate --key ~/.ssh/vt_owner --owner-principal owner@vibe-trading \
    --reviewer-principal <reviewer-principal> --reviewer-name "<Reviewer Name>" \
    --reviewer-pubkey vt_reviewer.pub --exclude yaz
```

Drop `--exclude yaz` only if Yaz had no development role. Commit and push the two `authorization/`
folders. The reviewer then pulls them.

**Founder: custodian designation** (only once a custodian is chosen):

```bash
mkdir -p autotrader/custody
cat > autotrader/custody/custodian_designation.json <<'J'
{"schema": "custodian-designation/1", "custodian_name": "<Name>",
 "custodian_public_key_hex": "<64 hex from custodian>",
 "custodian_key_sha256": "<fingerprint from custodian>",
 "attestation": "Natural person; not the founder, Yaz or a development agent; no economic interest in any candidate",
 "holdout_rule": "prospective: collected only after this designation; no pre-designation data", "designated_at": "<UTC ISO>"}
J
ssh-keygen -Y sign -f ~/.ssh/vt_owner -n vibe-trading-custody autotrader/custody/custodian_designation.json
```

**Reviewer** (after pulling the designations; your seed files stay local):

```bash
mkdir -m 700 -p ~/vt-seeds
$P4 reviewer-approve --key ~/.ssh/vt_reviewer --principal <reviewer-principal> --i-attest --notes "<notes>"
$P4 reviewer-commit  --key ~/.ssh/vt_reviewer --seed-file ~/vt-seeds/1c4.json
$P5 reviewer-approve --key ~/.ssh/vt_reviewer --principal <reviewer-principal> --i-attest --notes "<notes>"
$P5 reviewer-commit  --key ~/.ssh/vt_reviewer --seed-file ~/vt-seeds/1c5.json
```

Each command prints `wrote and signed …`. Send the founder these files, with their `.sig` files:
- 1C.4 `approval.json`, 1C.4 `seed_commitment.json`;
- 1C.5 `approval.json`, 1C.5 `seed_commitment.json`.

**Do not send `~/vt-seeds`.**

To **reject or amend** instead, write your reasons in plain text and do not sign. Nothing runs.

**Executor (agent), no signature.** It commits the records and runs `verify-pre-lock` and `lock`
for both phases. It pushes **one lock commit L** that holds both `lock.json` files, and reports L's
SHA.

### Session 2: after L is visible on GitHub

```bash
git fetch && git log -1 <L>       # check that L exists on research-validation-v2
# reviewer:
$P4 reviewer-reveal --key ~/.ssh/vt_reviewer --seed-file ~/vt-seeds/1c4.json --lock-commit <L>
$P5 reviewer-reveal --key ~/.ssh/vt_reviewer --seed-file ~/vt-seeds/1c5.json --lock-commit <L>
# founder:
$P4 owner-budget --key ~/.ssh/vt_owner --lock-commit <L>
$P5 owner-budget --key ~/.ssh/vt_owner --lock-commit <L> --output /home/jacki/projects/astrid-research/confirmations/1c5-run
```

The executor commits the four records and runs both confirmations under the signed caps. 1C.5 runs only in `/home/jacki/projects/astrid-research/confirmations/1c5-run`. Expect
about 25 + 50 minutes. It then publishes the raw results and the assessors' output.

### Session 3: qualification decisions (reviewer only)

1. Sign the completed 1C.5 checkpoint first (new in final.2). Check `/home/jacki/projects/astrid-research/confirmations/1c5-run/ledger.json` against the published
   status, then run:
   `ssh-keygen -Y sign -f ~/.ssh/vt_reviewer -n vibe-trading-1c5 /home/jacki/projects/astrid-research/confirmations/1c5-run/ledger.json`.
   Keep `sha256sum /home/jacki/projects/astrid-research/confirmations/1c5-run/ledger.json` in your own records. Refuse any later request to "resume" from an older
   ledger: that would be a rollback. If a run stopped abruptly (ledger status `running`), do not sign it until
   resource use has been independently reconciled.
2. Re-run both assessors yourself (you may assess a copy):
   - `python -m autotrader.research_dev.phase1c4.final.assess <run-dir>`;
   - `python -m autotrader.research_dev.phase1c5.final.assess <run-dir> --checkpoint-sha256 <your retained digest>`.
3. Write `decision.json` in each `authorization/` folder. List each claim (1C.4 mean and Sharpe;
   C5-A, B1, B2, C) as `qualified` or `not_qualified`, with your reasons.
4. Sign each file with `ssh-keygen -Y sign -f ~/.ssh/vt_reviewer -n vibe-trading-1c4` or
   `-n vibe-trading-1c5`.

A numerical pass does not oblige you to qualify a claim. A numerical fail cannot be qualified.


### Session 3b: dataset evidence pinning (reviewer; needed before any formal Phase 3 discovery)

The remediated intake (`phase3.pathways.eligibility`) only trusts dataset evidence records whose canonical
digest you supply from your own records. Nothing in the repository can pin them for you.

1. The founder sends `~/projects/astrid-research/qualification/dataset_evidence.json`. It contains founder-only
   values, so keep it private.
2. For each record, independently check the referenced artifacts:
   - snapshot, manifest, permit, coverage, instrument list, rights and audit hashes;
   - the booleans (`complete`, `point_in_time_verified`, `execution_feasible`);
   - the effective sample size and power figures.
3. If you agree, recompute the digest. The canonical form is JSON with sorted keys, separators `,` and `:`,
   and no NaN; `pathways.evidence_digest` computes it. Write a signed list of approved digests:
   `ssh-keygen -Y sign -f ~/.ssh/vt_reviewer -n vibe-trading-phase3-evidence approved_evidence.json`.
4. Retain that file yourself. Pinning a record never makes a dataset qualified by itself: the record's own
   fields must pass. As prepared, the alpaca-crypto record would open diagnostics only, and no record opens
   discovery.

## 8. Holdout collection and custody (custodian)

### 1. Wait for the designation

Start only after `custodian_designation.json` is signed and pushed. Nothing collected earlier, and
nothing the project already holds (all Phase 2 data, everything before 2024), can be holdout. The
custody service rejects seals that start before 2026-07-01.

### 2. Collect

Use the data source and symbols the founder names in the registered candidate protocol. Collect
with **your own** credentials or a feed you control. Store everything in a directory, mode 700,
that only your account can read.

Use one JSON file per dataset id:

```json
{"<SYMBOL>": {"timestamps": [...], "ohlcv": [[o, h, l, c, v], ...]}}
```

Timestamp format:
- daily bars: `YYYY-MM-DDT00:00:00`;
- intraday bars: ISO with an explicit offset.

### 3. Seal

```bash
python custodian_tool.py digest --file <protected-dir>/<dataset-id>.json
```

Write `seal_fields.json`:

```json
{"dataset_id": "<id>", "dataset_sha256": "<digest>", "start": "<first date>", "end": "<last date>"}
```

Then sign it:

```bash
python custodian_tool.py sign --key ~/custody-key/custodian_ed25519.pem --kind holdout_seal \
    --fields seal_fields.json --expires <ISO, e.g. 2027-12-31T00:00:00Z> --out seal.json
```

Send `seal.json` to the founder. It holds a digest and dates, no data. The file itself never moves.

### 4. Release

This happens once per registered candidate. You receive a candidate registration and protocol from
the founder.

1. Check that the candidate SHA and protocol hash match the published registry.
2. Sign three records, each with `custodian_tool.py sign`:
   - `validation_protocol`;
   - `candidate_approval`;
   - `validation_release`.
3. Run the evaluation on **your** machine:

```bash
python -m autotrader.validation_custody --public-key ~/custody-key/custodian_ed25519.pub.raw \
    --database ~/custody/custody.db --protected-dir <protected-dir> \
    --training-evidence-dir <dir the founder sends> <request.json>
```

The service grants one attempt. Send only the printed receipt to the founder; it is canonical JSON.
**Never send the holdout file or any per-bar output.**

### 5. Failures are final

A failed candidate is never re-evaluated on the same holdout. A new holdout window needs a new seal.

## 9. Expected outputs, all public and safe to share

| Step | Who | File | Contains |
|---|---|---|---|
| Key generation | reviewer | `vt_reviewer.pub` | public key |
| Key generation | custodian | `custodian_ed25519.pub.hex` | public key |
| Session 1 | founder | `authorization/allowed_signers`, `designation.json(.sig)` ×2 phases; `custody/custodian_designation.json(.sig)` | names, public keys, fingerprints |
| Session 1 | reviewer | `approval.json(.sig)`, `seed_commitment.json(.sig)` ×2 phases | digests and a hash, **no seed** |
| Lock | executor | `lock.json` ×2 in commit L | digests |
| Session 2 | reviewer | `seed_reveal.json(.sig)` ×2 phases | seed, salt and L (public from this point) |
| Session 2 | founder | `budget_authorization.json(.sig)` ×2 phases | caps, $0 |
| Session 3 | reviewer | `decision.json(.sig)` ×2 phases | per-claim decision |
| Holdout | custodian | `seal.json`, then one receipt per candidate | digest and dates; pass or fail receipt |

Never sent to anyone:
- private keys;
- passphrases;
- `~/vt-seeds/*` before the reveal;
- the holdout data;
- the custody database.
