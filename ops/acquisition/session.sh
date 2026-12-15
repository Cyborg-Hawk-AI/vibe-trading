#!/usr/bin/env bash
# Root part of one operator session: approve the given proposals (one typed phrase per provider batch),
# then run them in the given order. A batch that is not approved or fails never blocks the others.
#   sudo bash /opt/vibe-acq/current/src/ops/acquisition/session.sh <proposal.json>... [--days N]
set -uo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 2; }
DAYS=7; PROPOSALS=()
while (( $# )); do
  case $1 in --days) DAYS=$2; shift 2;; *) PROPOSALS+=("$1"); shift;; esac
done
(( ${#PROPOSALS[@]} )) || { echo "No proposals given" >&2; exit 2; }
REL=$(readlink -f /opt/vibe-acq/current); OPS=$REL/src/ops/acquisition; PY=$REL/python/bin/python3.12
# Root-protection of a file and every ancestor (stat/dirname via the secure PATH), checked before root sources it.
lib_trusted(){ local p=$1; [[ -f $p && ! -L $p ]] || return 1; while :; do
  [[ ! -L $p && $(stat -c %u "$p") == 0 ]] && (( (0$(stat -c %a "$p") & 022) == 0 )) || return 1
  [[ $p == / ]] && return 0; p=$(dirname "$p"); done; }
lib_trusted "$REL/src/ops/acquisition/preflight-lib.sh" || { echo "preflight-lib.sh or an ancestor is not root-protected" >&2; exit 1; }
. "$REL/src/ops/acquisition/preflight-lib.sh"
[[ -f $REL/RUNTIME_DIGEST && $(cat "$REL/RUNTIME_DIGEST") == "$(release_digest "$REL")" ]] || { echo "$REL differs from its install-time digest" >&2; exit 1; }
APPROVED=(); FAILED=(); SKIPPED=()
for p in "${PROPOSALS[@]}"; do
  b=$(basename "$p" .proposal.json)
  if [[ -e /var/lib/vibe-acq/published/$b ]]; then echo "== $b already published"; continue; fi
  if [[ -f /etc/vibe-acq/batches/$b.json ]] && "$PY" -I -B -c '
import json, sys
from datetime import UTC, datetime, timedelta
expires = datetime.fromisoformat(json.load(open(sys.argv[1]))["authorization"]["permit"]["expires"].replace("Z", "+00:00"))
sys.exit(0 if expires - datetime.now(UTC) > timedelta(hours=12) else 1)' "/etc/vibe-acq/batches/$b.json"; then
    echo "== $b: existing approval still valid; resuming without re-approval"; APPROVED+=("$b"); continue
  fi
  echo; echo "================ approve $b (a renewal resumes the same ledger, attempts and budgets)"
  if bash "$OPS/approve-batch.sh" "$p" "$DAYS"; then APPROVED+=("$b"); else SKIPPED+=("$b"); fi
done
for b in "${APPROVED[@]}"; do
  echo; echo "================ run $b"
  bash "$OPS/run-batch.sh" "$b" || bash "$OPS/run-batch.sh" "$b" --allow-partial || FAILED+=("$b")
done
echo; echo "Approved: ${APPROVED[*]:-none}"; echo "Not approved: ${SKIPPED[*]:-none}"; echo "Failed: ${FAILED[*]:-none}"
ls -1 /var/lib/vibe-acq/published 2>/dev/null | sed 's/^/Published: /'
