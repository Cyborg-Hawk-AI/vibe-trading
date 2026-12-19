#!/usr/bin/env bash
# Complete Phase 2A acquisition in one session. Run as yourself (not root) from the published worktree:
#   export SEC_CONTACT='<your contact email>'        # the SEC refuses requests without a contact
#   bash ops/acquisition/operator-session.sh
# Credentialed providers use DATABENTO_API_KEY, APCA_API_KEY_ID/APCA_API_SECRET_KEY and BEA_API_KEY from this shell;
# their batches are skipped when a key is absent. French factors stay deferred: INCLUDE_CONDITIONAL="french-factors".
# Databento is excluded unless INCLUDE_CONDITIONAL contains "databento" AND the owner exports DATABENTO_BUDGET_USD and
# DATABENTO_CREDIT_CONFIRMED_USD (remaining credit read in the Databento portal; the cap may not exceed it): zero spend.
# SEC is skipped when SEC_CONTACT is unset (the SEC refuses requests without a declared contact).
set -euo pipefail
CRED_FILE=${XDG_CONFIG_HOME:-$HOME/.config}/vibe-trading/credentials.env
if [[ -f $CRED_FILE ]]; then  # saved by persist-credentials.sh; used only by this session and its children
  [[ $(stat -c %U:%a "$CRED_FILE") == "$(id -un):600" ]] || { echo "$CRED_FILE must be yours with mode 600" >&2; exit 1; }
  set -a; . "$CRED_FILE"; set +a
fi
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# Consolidated founder inputs (typed here, in the trusted terminal; nothing is sent to an agent).
if [[ -z ${SEC_CONTACT+x} ]]; then read -r -p "SEC contact address for the SEC User-Agent (blank: skip SEC): " SEC_CONTACT; fi
if [[ " ${INCLUDE_CONDITIONAL:-} " == *" databento "* && -z ${DATABENTO_CREDIT_CONFIRMED_USD:-} ]]; then
  read -r -p "Databento remaining credit shown at databento.com > Billing, in USD (blank: skip Databento): " DATABENTO_CREDIT_CONFIRMED_USD
  if [[ -z $DATABENTO_CREDIT_CONFIRMED_USD ]]; then INCLUDE_CONDITIONAL=${INCLUDE_CONDITIONAL//databento/}; fi
  DATABENTO_BUDGET_USD=${DATABENTO_BUDGET_USD:-60}
  export DATABENTO_CREDIT_CONFIRMED_USD DATABENTO_BUDGET_USD
fi
KIT=${KIT:-$HOME/projects/phase2a-acquisition-kit}
PY=${PY:-$HOME/projects/research-venv/bin/python}
STORE_MIB=${STORE_MIB:-49152}
# faironchain b1 and alpaca-crypto b1 (daily) are published; their IDs are consumed.
ORDER=(treasury-par-1990-2023-b2 bls-macro-1990-2023-b1 bea-nipa-1990-2023-b1 sec-fsds-2009-2023-b1
       alpaca-stocks-2016-2023-b2 alpaca-crypto-2021-2023-b2)
declare -A CONDITIONAL=([french-factors]=french-factors-1926-2023-b1 [databento]=databento-equities-b2)
for name in ${INCLUDE_CONDITIONAL:-}; do ORDER+=("${CONDITIONAL[$name]:?unknown provider $name}"); done

echo "== 1. release: clean, published commit"
git -C "$REPO" diff --quiet && git -C "$REPO" diff --cached --quiet || { echo "Worktree has uncommitted changes" >&2; exit 1; }
C=$(git -C "$REPO" rev-parse HEAD)
git -C "$REPO" fetch -q origin research-validation-v2
git -C "$REPO" merge-base --is-ancestor "$C" origin/research-validation-v2 || { echo "$C is not on research-validation-v2" >&2; exit 1; }
echo "release $C"

echo "== 2. disk space"
need_var=$(( (STORE_MIB + 1024) * 1048576 ))
[[ -e /var/lib/vibe-acq/store.img ]] && need_var=$(( 1024 * 1048576 ))
need_home=$(( 10 * 1073741824 ))
free_var=$(df -B1 --output=avail /var/lib | tail -1 | tr -d ' ')
free_home=$(df -B1 --output=avail "$HOME" | tail -1 | tr -d ' ')
if [[ $(stat -c %d /var/lib) == $(stat -c %d "$HOME") ]]; then
  # One filesystem: the store image and the Parquet datasets compete for the same free space.
  (( free_var >= need_var + need_home )) || { echo "Shared filesystem has $free_var bytes free, needs $((need_var + need_home))" >&2; exit 1; }
else
  (( free_var >= need_var )) || { echo "/var/lib has $free_var bytes free, needs $need_var" >&2; exit 1; }
  (( free_home >= need_home )) || { echo "$HOME has $free_home bytes free, needs $need_home" >&2; exit 1; }
fi
echo "free: /var/lib $((free_var >> 30)) GiB, home $((free_home >> 30)) GiB"

echo "== 3. root-owned release, pinned runtime, preflight"
BUNDLE=$KIT/release-$C.bundle
[[ -f $BUNDLE ]] || git -C "$REPO" bundle create "$BUNDLE" HEAD "refs/heads/$(git -C "$REPO" branch --show-current)"
sudo install -d -m 0755 /opt/vibe-acq
sudo test -d /opt/vibe-acq/repo.git || sudo git init -q --bare /opt/vibe-acq/repo.git
sudo git -C /opt/vibe-acq/repo.git fetch -q "$BUNDLE" "refs/heads/*:refs/heads/*"
sudo git -C /opt/vibe-acq/repo.git cat-file -e "$C^{commit}"
sudo git -C /opt/vibe-acq/repo.git show "$C:ops/acquisition/stage0.sh" | sudo tee /root/stage0.sh >/dev/null
sudo bash /root/stage0.sh "$C" "$STORE_MIB"
[[ $(sudo readlink -f /opt/vibe-acq/current) == /opt/vibe-acq/releases/$C ]] || { echo "current release is not $C" >&2; exit 1; }
[[ -z $(sudo find /opt/vibe-acq /root/stage0.sh \( ! -user root -o -perm /022 \) ! -type l -print -quit) ]] \
  || { echo "release tree is not exclusively root-owned and root-writable" >&2; exit 1; }
sudo env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 /opt/vibe-acq/current/python/bin/python3.12 -I -B -c '
import json, sys
r = json.load(open("/var/lib/vibe-acq/receipts/latest.json"))
assert r["status"] == "pass" and r["release"] == sys.argv[1], r
import autotrader.acquisition_batch as b
print("preflight pass; runtime", sys.version.split()[0], "adapters", len(b.ADAPTERS))' "$C"

echo "== 4a. provider credentials (root-only files for the worker) and metadata-only entitlement checks"
bash "$REPO/ops/acquisition/install-credentials.sh"
"$PY" -I "$REPO/ops/acquisition/verify_providers.py" --out "$KIT/provider-verification.json"

echo "== 4. proposals (built now: destination addresses rotate)"
P=$KIT/proposals; rm -rf "$P"; mkdir -p "$P"
SEC_ARGS=(); [[ -n ${SEC_CONTACT:-} ]] && SEC_ARGS=(--sec-user-agent "Vibe Trading Research $SEC_CONTACT")
[[ " ${INCLUDE_CONDITIONAL:-} " == *" databento "* ]] || unset DATABENTO_BUDGET_USD
"$PY" -I "$REPO/ops/acquisition/build_proposals.py" --repo "$REPO" --out "$P" "${SEC_ARGS[@]}"
FILES=(); for b in "${ORDER[@]}"; do [[ -f $P/$b.proposal.json ]] && FILES+=("$P/$b.proposal.json"); done
echo "eligible, in order: ${ORDER[*]}"

echo "== 5. approve once per provider batch, then acquire (root, confined worker)"
sudo bash /opt/vibe-acq/current/src/ops/acquisition/session.sh "${FILES[@]}" || true

echo "== 6. process, categorise, append, report and publish metadata"
bash "$REPO/ops/acquisition/integrate-published.sh"
