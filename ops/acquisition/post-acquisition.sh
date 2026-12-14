#!/usr/bin/env bash
# Consolidated post-provisioning workflow (developer side, unprivileged, no new network requests to providers).
# Run after operator-session.sh has published at least one batch:
#   bash ops/acquisition/post-acquisition.sh
# Steps: integrate every published batch (idempotent) -> regenerate the measured status -> freeze one Class C
# development snapshot per populated category -> targeted tests -> publish metadata only (non-force).
# Raw and normalized data stay outside Git. Nothing here signs, runs as root, or grants qualification.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PY=${PY:-$HOME/venvs/vt1c4lock/bin/python}
ROOT=${VIBE_HISTORICAL_ROOT:-$REPO/autotrader/state/data/historical}
SNAPSHOTS=${SNAPSHOTS:-$REPO/autotrader/state/snapshots}
export VIBE_HISTORICAL_ROOT=$ROOT PYTHONPATH=$REPO OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
cd "$REPO"

echo "== 0. preconditions"
[[ -d /var/lib/vibe-acq/published ]] || { echo "No acquisition host store; run operator-session.sh first" >&2; exit 1; }
n=$(find /var/lib/vibe-acq/published -mindepth 1 -maxdepth 1 -type d | wc -l)
(( n > 0 )) || { echo "No published batches yet" >&2; exit 1; }
git diff --quiet && git diff --cached --quiet || { echo "Worktree has uncommitted changes" >&2; exit 1; }
git fetch -q origin research-validation-v2 && git merge -q --ff-only origin/research-validation-v2

echo "== 1. integrate $n published batches (verifies signatures and hashes; commits and pushes the coverage report)"
PY=${INTEGRATE_PY:-$HOME/projects/research-venv/bin/python} bash ops/acquisition/integrate-published.sh

echo "== 2. measured status"
"$PY" -m autotrader.phase2a_status

echo "== 3. Class C development snapshots (outside Git, read-only, content-addressed)"
mkdir -p "$SNAPSHOTS"
while IFS= read -r meta; do
  cat=${meta#"$ROOT"/}; cat=${cat%/dataset.json}
  "$PY" -m autotrader.research_snapshot freeze --root "$ROOT" --out "$SNAPSHOTS" --category "$cat" \
    --purpose "Phase 2A development snapshot of $cat (unregistered; register before any outcome is read)" \
    || echo "!! snapshot refused for $cat (see message); others continue"
done < <(find "$ROOT" -name dataset.json -not -path '*/.*' | sort)
"$PY" -m autotrader.phase2a_status >/dev/null  # status now lists the snapshot registry

echo "== 4. targeted tests"
"$PY" -m pytest -q -p no:cacheprovider autotrader/tests/test_phase2a0.py autotrader/tests/test_acquisition_processing.py \
  autotrader/tests/test_research_registration.py | tail -1

echo "== 5. publish metadata only (non-force)"
git add autotrader/PHASE_2A_STATUS.json
if ! git diff --cached --quiet; then
  git commit -q -m "Phase 2A measured status after acquisition (metadata only)"
  git fetch -q origin research-validation-v2
  git merge-base --is-ancestor origin/research-validation-v2 HEAD || { echo "remote moved; rebase needed" >&2; exit 1; }
  git push -q origin HEAD:research-validation-v2
fi
echo "local $(git rev-parse HEAD); remote $(git ls-remote origin refs/heads/research-validation-v2 | cut -c1-40)"
