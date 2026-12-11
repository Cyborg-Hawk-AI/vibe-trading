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
OPS=$(readlink -f /opt/vibe-acq/current)/src/ops/acquisition
APPROVED=(); FAILED=(); SKIPPED=()
for p in "${PROPOSALS[@]}"; do
  b=$(basename "$p" .proposal.json)
  if [[ -e /var/lib/vibe-acq/published/$b ]]; then echo "== $b already published"; continue; fi
  echo; echo "================ approve $b"
  if bash "$OPS/approve-batch.sh" "$p" "$DAYS"; then APPROVED+=("$b"); else SKIPPED+=("$b"); fi
done
for b in "${APPROVED[@]}"; do
  echo; echo "================ run $b"
  bash "$OPS/run-batch.sh" "$b" || bash "$OPS/run-batch.sh" "$b" --allow-partial || FAILED+=("$b")
done
echo; echo "Approved: ${APPROVED[*]:-none}"; echo "Not approved: ${SKIPPED[*]:-none}"; echo "Failed: ${FAILED[*]:-none}"
ls -1 /var/lib/vibe-acq/published 2>/dev/null | sed 's/^/Published: /'
