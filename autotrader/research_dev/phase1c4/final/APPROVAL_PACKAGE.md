# Phase 1C.4 confirmation — consolidated approval package

Everything that can be done without human authority is done. The implementation is committed and
pushed, tested in a fresh checkout, and benchmarked; development evidence is preserved. The
confirmation **has not run**. The runner refuses to start until all six records below exist and
verify, and none exists yet.

Claude prepared this package and cannot approve, sign, supply the seed or attest independence.
Codex wrote the unrecoverable implementation, so it cannot review this one as an independent
party either.

## Minimum signing steps (added 2026-12-14): two rounds, four signatures

As of `a626ddf`, no reviewer identity, reviewer public key or signed record exists; neither
GitHub nor this machine holds one. This machine has no SSH key at all. A statement in chat
that review was obtained is not a record the runner can verify, and Claude will not sign for
anyone. `final/sign.py` makes each signature one command (tested end to end in
`test_signing_helper_builds_a_verifiable_chain`). Run every command from a checkout of
`research-validation-v2` with `PYTHONPATH=$PWD`.

**Round 1, before the lock**

- **Reviewer**, on their own machine, after reviewing `67757ca` (or any later commit with the
  same digests). Keep `~/vt1c4-seed.json` secret and offline.

  ```bash
  ssh-keygen -t ed25519 -f ~/.ssh/vt1c4_reviewer -C reviewer        # if no key yet
  python -m pytest -q autotrader/research_dev/phase1c4/final/tests   # expect 48 passed
  python -m autotrader.research_dev.phase1c4.final.sign reviewer-approve --key ~/.ssh/vt1c4_reviewer \
      --principal REVIEWER_EMAIL --notes "what was reviewed" --i-attest
  python -m autotrader.research_dev.phase1c4.final.sign reviewer-commit --key ~/.ssh/vt1c4_reviewer \
      --seed-file ~/vt1c4-seed.json
  ```

  The reviewer then sends Jackie four public files plus their public key:
  `approval.json(.sig)`, `seed_commitment.json(.sig)` and `vt1c4_reviewer.pub`.
- **Owner (Jackie)**, in WSL on this machine, in `~/projects/vt-1c4-confirm`:

  ```bash
  ssh-keygen -t ed25519 -f ~/.ssh/vt1c4_owner -C owner               # once
  python -m autotrader.research_dev.phase1c4.final.sign owner-designate --key ~/.ssh/vt1c4_owner \
      --owner-principal OWNER_EMAIL --reviewer-principal REVIEWER_EMAIL --reviewer-name "NAME" \
      --reviewer-github LOGIN --reviewer-pubkey /path/vt1c4_reviewer.pub
  ```

- **Executor (Claude):**
  1. Commit the records.
  2. Run `authorization verify-pre-lock`, then `authorization lock`.
  3. Commit and push the lock commit, **L**.

**Round 2, after L is on GitHub**

- **Reviewer:**

  ```bash
  python -m autotrader.research_dev.phase1c4.final.sign reviewer-reveal --key ~/.ssh/vt1c4_reviewer \
      --seed-file ~/vt1c4-seed.json --lock-commit L
  ```

- **Owner**, signing the budget Jackie approved in writing (4,200 CPU-s, 512 MiB, 100 MiB,
  3 workers, USD 0, valid for 7 days):

  ```bash
  python -m autotrader.research_dev.phase1c4.final.sign owner-budget --key ~/.ssh/vt1c4_owner --lock-commit L
  ```

- **Executor:** commit both records. Then run `verify`, `runner run`, `assess`, and publish
  (see the end of this document). No further human step is needed until the reviewer's
  qualification decision.

## What is being approved

| Item | Value |
|---|---|
| Implementation commit | `67757cae5d3321414ddeaa451bd8d0d7c0151dff` (`research-validation-v2`). **A reconstruction by Claude, not Codex's reviewed `9a872509`.** |
| Protocol | `autotrader/research_dev/phase1c4/final/PROTOCOL.md`, sha256 `a8ffe2ed396fd4d3c869ef2948c42a0ff3bd68f9d8c67249e3d09d70d06b350a` |
| Implementation digest | `4d1d0a5f303af7482806c9797b1e5ceca709a11850976504353e562a23140d1a` (15 files listed in `authorization.IMPLEMENTATION_FILES`) |
| Matrix digest | `479155b592bd01916da5aadd3451330b15037c843fd39c16e2190bb0935fba61`: 360 core × 200,000 + 20 stress × 10,000 = **72,200,000 trials** |
| Method | D2 EWC t, ν = ⌊0.4 n^(2/3)⌋ = 15/25/40, t(ν) critical values; mean and Sharpe qualified **separately** |
| Acceptance | 1C.3 windows and gates unchanged (size [.04,.06]; coverages [.935,.965]; refusals ≤ .005; Gaussian mean power ≥ oracle − .05; simultaneous CP at .05/2880) |
| Budget requested | **4,200 CPU-seconds, 512 MiB RAM (aggregate PSS), 100 MiB storage, 3 worker processes, USD 0**, local WSL2 machine only |
| Measured / projected | rehearsal 1.9M trials: 73.7 CPU-s, peak 414.5 MiB, 0.58 MiB. Full run: ≈ 2,500 CPU-s, ≈ 415 MiB, ≈ 22 MiB, ≈ 14 min wall (`READINESS.json`) |
| Known risks to accept or reject | ma_neg n=252/504 size and coverage near the window edge; mean power at ar_neg n=252, effect .10 (development margin −.040 against the −.05 gate); the implementation's novelty |

## Decisions and signers

| # | Decision | Signer | Record (in `final/authorization/`) |
|---|---|---|---|
| 1 | Designate the independent reviewer and register both public keys | **Owner (Jackie)** | `allowed_signers`, `designation.json` + `.sig` |
| 2 | Review the implementation and protocol; approve, amend or reject; accept the risks above; attest independence | **Independent reviewer** | `approval.json` + `.sig` |
| 3 | Choose a secret seed and publish its commitment | **Independent reviewer** | `seed_commitment.json` + `.sig` |
| 4 | Create the lock (mechanical; verifies 1–3 first) | executor (Claude or Jackie) | `lock.json`, committed: **lock commit L** |
| 5 | Reveal seed and salt, naming L | **Independent reviewer** | `seed_reveal.json` + `.sig` |
| 6 | Authorize the compute budget for L | **Owner (Jackie)** | `budget_authorization.json` + `.sig` |

**Reviewer eligibility.** The reviewer is a human who did not design, implement, run or direct
Phase 1C.4 methods or code. That excludes Claude, Codex, the owner, and anyone who edited
`research_dev/phase1c4`. Yaz may serve only if Yaz had none of these roles; the owner decides and
records it in the designation. The reviewer must be able to read Python and the statistics in
`PROTOCOL.md`. Templates for every record are in `final/authorization_templates/`.

## Exact procedure

Use any Linux/WSL shell with OpenSSH ≥ 8.2. Each signer uses a personal ed25519 key whose public
half is on their GitHub account, or creates one with
`ssh-keygen -t ed25519 -f ~/.ssh/vt1c4 -C <principal>`. **Never send private keys, and never
commit them.**

```bash
# Reviewer: get the code and the locked runtime
git clone https://github.com/Cyborg-Hawk-AI/vibe-trading && cd vibe-trading
git checkout 67757cae5d3321414ddeaa451bd8d0d7c0151dff
uv venv -p 3.12.14 .venv && uv pip install -p .venv/bin/python -r autotrader/requirements.txt numpy==2.2.6 scipy==1.18.1
export PYTHONPATH=$PWD OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
.venv/bin/python -m pytest -q autotrader/research_dev/phase1c4/final/tests      # expect 48 passed
.venv/bin/python -m autotrader.research_dev.phase1c4.final.authorization digests  # must equal the table above

# 1. Owner: designation (fingerprint: ssh-keygen -l -E sha256 -f reviewer.pub)
A=autotrader/research_dev/phase1c4/final/authorization; mkdir -p $A
#    write $A/allowed_signers and $A/designation.json from the templates, then:
ssh-keygen -Y sign -f ~/.ssh/vt1c4 -n vibe-trading-1c4 $A/designation.json

# 2. Reviewer: approval (implementation_commit and the three digests from above)
ssh-keygen -Y sign -f ~/.ssh/vt1c4 -n vibe-trading-1c4 $A/approval.json

# 3. Reviewer: seed. Keep SEED and SALT secret and offline until step 5.
python3 -c "import secrets; print(secrets.randbits(63)); print(secrets.token_hex(16))"
.venv/bin/python -m autotrader.research_dev.phase1c4.final.authorization commit-seed --seed SEED --salt-hex SALT
#    write $A/seed_commitment.json (commitment + published_at, UTC), then:
ssh-keygen -Y sign -f ~/.ssh/vt1c4 -n vibe-trading-1c4 $A/seed_commitment.json
#    send the four public records and their .sig files to the executor (they contain no secrets)

# 4. Executor: commit records 1-3, verify, lock, push
git add $A && git commit -m "Phase 1C.4 pre-lock authorization records" && \
  python -m autotrader.research_dev.phase1c4.final.authorization verify-pre-lock && \
  python -m autotrader.research_dev.phase1c4.final.authorization lock && \
  git add $A/lock.json && git commit -m "Phase 1C.4 confirmation lock" && git push   # L = this commit

# 5. Reviewer, after seeing L on GitHub: seed_reveal.json {seed, salt_hex, lock_commit: L, revealed_at}
ssh-keygen -Y sign -f ~/.ssh/vt1c4 -n vibe-trading-1c4 $A/seed_reveal.json

# 6. Owner: budget_authorization.json {lock_commit: L, 4200, 512, 100, workers 3, usd 0, valid_until}
ssh-keygen -Y sign -f ~/.ssh/vt1c4 -n vibe-trading-1c4 $A/budget_authorization.json
#    commit both records with their .sig files (no other change is allowed after L) and push
```

## What happens automatically after step 6

The executor (Claude, in this repository's WSL checkout `~/projects/vt-1c4-confirm`) runs:

```bash
git fetch && git checkout --detach origin/research-validation-v2
export PYTHONPATH=$PWD OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
~/venvs/vt1c4lock/bin/python -m autotrader.research_dev.phase1c4.final.authorization verify
~/venvs/vt1c4lock/bin/python -m autotrader.research_dev.phase1c4.final.runner run ~/projects/phase1c4-confirmation
~/venvs/vt1c4lock/bin/python -m autotrader.research_dev.phase1c4.final.assess ~/projects/phase1c4-confirmation
```

1. Verify the full chain: signatures, digests, lock ancestry, seed commitment, runtime, unexpired
   budget, USD 0.
2. Run all 380 cells under the signed caps, with per-block checkpoints. An interruption resumes
   bit for bit.
3. If a cap is reached, stop, keep every checkpoint and report the exact remaining workload. Caps
   are never raised without a new owner signature.
4. Re-assess independently from raw flags: per-cell summaries, manifest, separate mean and Sharpe
   numerical verdicts, every failed endpoint, stress kept apart.
5. Publish the raw cell files (about 22 MiB), manifests and assessment to `research-validation-v2`
   with non-force pushes, verifying the remote SHA.
6. Hand the result to the reviewer, who re-runs `assess` and grants or denies qualification for the
   mean and the Sharpe ratio separately.

A failed estimand is reported as failed. There is no rerun with another seed, no wider windows
and no redesign under this protocol.
