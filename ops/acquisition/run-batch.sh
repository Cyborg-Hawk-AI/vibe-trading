#!/usr/bin/env bash
# Execute an approved batch end to end under the confined worker, then publish it read-only.
#   sudo bash /opt/vibe-acq/current/src/ops/acquisition/run-batch.sh <batch_id> [--allow-partial]
# Resumable: rerunning continues incomplete objects within the signed retry and budget limits.
set -euo pipefail
umask 022
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 2; }
BATCH=${1:?batch id}; PARTIAL=${2:-}
[[ $BATCH =~ ^[A-Za-z0-9_-]{1,80}$ ]] && [[ -z $PARTIAL || $PARTIAL == --allow-partial ]] || { echo "bad arguments" >&2; exit 2; }
REL=$(readlink -f /opt/vibe-acq/current); PY=$REL/python/bin/python3.12; COMMIT=$(cat "$REL/RELEASE")
RUN=(env -i PATH=/usr/bin:/bin HOME=/nonexistent PYTHONDONTWRITEBYTECODE=1 "$PY" -I -B)
# Root-protection of a file and every ancestor (stat/dirname via the secure PATH), checked before root sources it.
lib_trusted(){ local p=$1; [[ -f $p && ! -L $p ]] || return 1; while :; do
  [[ ! -L $p && $(stat -c %u "$p") == 0 ]] && (( (0$(stat -c %a "$p") & 022) == 0 )) || return 1
  [[ $p == / ]] && return 0; p=$(dirname "$p"); done; }
lib_trusted "$REL/src/ops/acquisition/preflight-lib.sh" || { echo "preflight-lib.sh or an ancestor is not root-protected" >&2; exit 1; }
. "$REL/src/ops/acquisition/preflight-lib.sh"
DIGEST=$(release_digest "$REL")
[[ -f $REL/RUNTIME_DIGEST && $(cat "$REL/RUNTIME_DIGEST") == "$DIGEST" ]] || { echo "$REL differs from its install-time digest" >&2; exit 1; }
W=vibe-acq; STORE=/var/lib/vibe-acq/store; IMG=/var/lib/vibe-acq/store.img
PLAN=/etc/vibe-acq/batches/$BATCH.json; KEY=/var/lib/vibe-acq/approvals/$BATCH/authority.pub.raw
DEST=/var/lib/vibe-acq/published/$BATCH
LOG=/var/log/vibe-acq/run-$BATCH-$(date -u +%Y%m%dT%H%M%SZ).log
exec > >(tee "$LOG") 2>&1
for f in "$PLAN" /etc/vibe-acq/worker.json "$KEY"; do
  [[ -f $f && ! -L $f && $(stat -c %u "$f") == 0 && $(( 0$(stat -c %a "$f") & 022 )) == 0 ]] || { echo "$f must be root-owned" >&2; exit 1; }
done
[[ ! -e $DEST ]] || { echo "$BATCH already published at $DEST" >&2; exit 2; }

"${RUN[@]}" - "$COMMIT" "$DIGEST" <<'EOF'
import json, os, sys
from datetime import UTC, datetime, timedelta
path = os.path.realpath("/var/lib/vibe-acq/receipts/latest.json")
info = os.stat(path)
receipt = json.load(open(path))
age = datetime.now(UTC) - datetime.fromisoformat(receipt["recorded_at"].replace("Z", "+00:00"))
if (info.st_uid != 0 or info.st_mode & 0o022 or not path.startswith("/var/lib/vibe-acq/receipts/")
        or receipt["status"] != "pass" or receipt["release"] != sys.argv[1] or age > timedelta(days=7)
        or receipt.get("runtime_digest") != sys.argv[2]):
    sys.exit(f"Preflight receipt is missing, failing, stale or for another release: {path}")
print(f"preflight receipt {path} ok ({age})")
EOF
INFO=$("${RUN[@]}" -m autotrader.acquisition_batch validate --plan "$PLAN" --authority-key "$KEY" --caller vibe-acq-worker)
echo "$INFO"
read -r ALLOW STORAGE MAXSEC < <("${RUN[@]}" -c '
import json, sys
info = json.loads(sys.argv[1])
allow = ",".join(f"{ip}/32" for ip in info["destinations"])
print(allow, info["budgets"]["max_storage_bytes"], min(86400, 120 + 90 * info["budgets"]["max_requests"]))' "$INFO")
ALLOW=${ALLOW//,/ }
mountpoint -q "$STORE" || mount -o loop,nodev,nosuid,noexec "$IMG" "$STORE"
FREE=$(df -B1 --output=avail "$STORE" | tail -1 | tr -d ' ')
(( FREE >= STORAGE )) || { echo "Store has $FREE bytes free; batch budget needs $STORAGE" >&2; exit 1; }

WORKER=(systemd-run --quiet --wait --pipe --collect --uid="$W" --gid="$W" "${WORKER_CONFINE[@]}"  # verified by preflight
  --property=ReadWritePaths=$STORE --property=RequiresMountsFor=$STORE)
# env -i clears the unit environment, which would also drop the CREDENTIALS_DIRECTORY that systemd sets for
# LoadCredential (systemd-run escapes the %d specifier, so it cannot be named on the command line). The shim forwards
# exactly that one variable, only when systemd set it; nothing else survives env -i.
CMD=(/bin/sh -c 'exec /usr/bin/env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 ${CREDENTIALS_DIRECTORY:+CREDENTIALS_DIRECTORY="$CREDENTIALS_DIRECTORY"} "$@"' vibe-acq-worker
     "$PY" -I -B -m autotrader.acquisition_batch)
CREDS=()  # provider credentials go to the run step only, through systemd LoadCredential (never on disk in the store)
for name in $("${RUN[@]}" -c '
import json, sys
names = {"alpaca": ["alpaca-key-id", "alpaca-secret"], "databento": ["databento"], "bea": ["bea"]}
plan = json.load(open(sys.argv[1]))["authorization"]["permit"]["objects"]
print(" ".join(sorted({n for o in plan if o.get("credential") for n in names[o["credential"]]})))' "$PLAN"); do
  f=/etc/vibe-acq/credentials/$name
  [[ -f $f && ! -L $f && $(stat -c %u:%a "$f") == 0:600 ]] || { echo "Missing root-only credential $f; run install-credentials.sh" >&2; exit 1; }
  CREDS+=(--property=LoadCredential=$name:$f)
done
echo "== recover interrupted attempts (no network; they stay charged against the retry budget)"
"${WORKER[@]}" --property=IPAddressDeny=any --property=RuntimeMaxSec=120 "${CMD[@]}" recover --batch-id "$BATCH" --worker-stopped
echo "== run $BATCH (egress only to $ALLOW, max ${MAXSEC}s)"
"${WORKER[@]}" "${CREDS[@]}" --property=IPAddressDeny=any --property="IPAddressAllow=$ALLOW" --property=RuntimeMaxSec="$MAXSEC" \
  "${CMD[@]}" run --plan "$PLAN"
echo "== promote (no network)"
"${WORKER[@]}" --property=IPAddressDeny=any --property=RuntimeMaxSec=600 \
  "${CMD[@]}" promote --plan "$PLAN" ${PARTIAL:+--allow-partial}
echo "== publish (root, offline, verified release)"
"${RUN[@]}" -m autotrader.acquisition_batch publish --plan "$PLAN" --authority-key "$KEY" --store "$STORE" --destination "$DEST"
chown -R root:root "$DEST"; chmod 0755 "$DEST" "$DEST/raw"
echo "Published $DEST. Log $LOG (sha256 $(sha256sum "$LOG" | cut -c1-64))"
