#!/usr/bin/env bash
# One operator session: approve every proposal in a directory (one typed phrase per provider batch), then run them.
#   sudo bash /opt/vibe-acq/current/src/ops/acquisition/session.sh <proposals-dir> [expiry-days, default 7]
# Uses only the verified release's approve-batch.sh and run-batch.sh; nothing here signs or fetches on its own.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 2; }
DIR=${1:?proposals directory}; DAYS=${2:-7}
OPS=$(readlink -f /opt/vibe-acq/current)/src/ops/acquisition
mapfile -t PROPOSALS < <(find "$DIR" -maxdepth 1 -type f -name '*.proposal.json' | sort)
(( ${#PROPOSALS[@]} )) || { echo "No proposals in $DIR" >&2; exit 1; }
APPROVED=()
for p in "${PROPOSALS[@]}"; do
  b=$(basename "$p" .proposal.json)
  if [[ -e /var/lib/vibe-acq/published/$b ]]; then echo "== $b already published; skipping"; continue; fi
  echo; echo "================ approve $b"
  if bash "$OPS/approve-batch.sh" "$p" "$DAYS"; then APPROVED+=("$b"); else echo "== $b not approved; continuing"; fi
done
FAILED=()
for b in "${APPROVED[@]}"; do
  echo; echo "================ run $b"
  bash "$OPS/run-batch.sh" "$b" || bash "$OPS/run-batch.sh" "$b" --allow-partial || FAILED+=("$b")
done
echo; echo "Approved: ${APPROVED[*]:-none}"; echo "Failed:   ${FAILED[*]:-none}"
ls -1 /var/lib/vibe-acq/published 2>/dev/null | sed 's/^/Published: /'
