# Founder action checklist (only these remain; everything else independently remediable is done)

Agents never sign, never enter secrets and never use `wsl -u root`.

## A. Money and data (one sitting, about 30–60 minutes)
1. **Databento portal (billing/usage).** Confirm there is zero usage on 2026-12-15 and note the remaining credit.
   Do not approve the Databento b2 batch if any usage appears; send the usage lines instead.
2. **Rebase your checkout.** In `~/projects/vibe-trading-phase2a`:
   `git pull --rebase origin research-validation-v2`.
   Your local 491c4da drops as a duplicate.
3. **Operator session.** Run `INCLUDE_CONDITIONAL=databento bash ops/acquisition/operator-session.sh`. It
   installs the new release and runs preflight.
   - Enter the verified credit figure.
   - Type the approvals for: treasury-par b2, bls b1, bea b1, sec-fsds b1, alpaca-stocks b2, alpaca-crypto b2,
     databento-equities b2.
4. **Post-acquisition.** Run `bash ops/acquisition/post-acquisition.sh`. The agent then rebuilds snapshots,
   audits and evidence records.
5. **Account fee plan.** Confirm whether any live-data or platform fee applies, and the minimum order notional.
   Both are UNVERIFIED inputs to the capital-efficiency table.

## B. Decisions (no data needed)
6. **Addendum 001.**
   - §A1: Option A (60-minute minimum hold) or B.
   - §A2: the MVDC level (proposed $10,000), superseded by Addendum 002 §C if approved.
   - §A5: admit crypto families B–F.
7. **Addendum 002.**
   - §A: estimator applicability, from IC-1.
   - §B–E: intraday, C9a/C9b, prioritization, portfolio qualification.
8. **Strategy use of FairOnChain** (family D): yes or no. If yes, execution evidence (gas, MEV, failures) must
   be sourced first.

## C. Independent people (three sessions; see onboarding §7)
9. Send the reviewer `autotrader/REVIEWER_CUSTODIAN_ONBOARDING.md`. In Session 1, owner-designate for 1C.4 and
   1C.5; designate a custodian if one is chosen.
10. Session 2: after lock commit L, run owner-budget for both. 1C.5 uses
    `--output /home/jacki/projects/astrid-research/confirmations/1c5-run`.
11. Session 3: the reviewer signs the 1C.5 ledger and the decisions, and pins dataset evidence (3b). Send the
    reviewer `~/projects/astrid-research/qualification/dataset_evidence.json` privately.

## D. Before Phase 4 (not now)
12. Employer compliance approval in writing. Phase 4 also needs a validated candidate, which does not exist.
