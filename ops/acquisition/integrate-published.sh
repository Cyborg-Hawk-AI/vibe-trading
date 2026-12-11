#!/usr/bin/env bash
# Developer side, no network except git: integrate every published batch into the historical tree,
# write the cumulative coverage and sufficiency report, then commit and push that report (metadata only).
#   bash ops/acquisition/integrate-published.sh
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PY=${PY:-$HOME/projects/research-venv/bin/python}
DATASETS=${DATASETS:-$HOME/projects/phase2a-datasets}
ROOT=${VIBE_HISTORICAL_ROOT:-$REPO/autotrader/state/data/historical}
RUN=(env -u PYTHONPATH "$PY" -I -c 'import sys; sys.path.insert(0, sys.argv.pop(1)); from autotrader.acquisition_processing import main; main(sys.argv[1:])' "$REPO")
mkdir -p "$DATASETS" "$ROOT"
PUBLISHED=${PUBLISHED:-/var/lib/vibe-acq/published}; APPROVALS=${APPROVALS:-/var/lib/vibe-acq/approvals}
for dir in "$PUBLISHED"/*/; do
  b=$(basename "$dir"); key=$APPROVALS/$b/authority.pub.raw
  [[ -r $dir/manifest.json && -r $key ]] || { echo "skip $b: not readable by $(id -un)"; continue; }
  if [[ -e $DATASETS/$b/dataset.json ]]; then
    echo "== $b: dataset exists; integrating (idempotent)"
    env -u PYTHONPATH "$PY" -I -c 'import sys; sys.path.insert(0, sys.argv[1]); from autotrader.acquisition_processing import integrate; print(integrate(sys.argv[2], sys.argv[3]))' \
      "$REPO" "$DATASETS/$b" "$ROOT" || echo "!! $b integration failed; others continue"
  else
    echo "== $b"
    "${RUN[@]}" --published "$dir" --authority-key "$key" --out "$DATASETS/$b" --integrate --root "$ROOT" || echo "!! $b failed; others continue"
  fi
done
OUT=${REPORT:-$REPO/autotrader/PHASE_2A_HISTORICAL_COVERAGE.json}
"${RUN[@]}" --report "$OUT" --root "$ROOT"
"$PY" -I -c 'import json,sys
r = json.load(open(sys.argv[1]))
print(json.dumps(r["observations_by_evidence_type"]))
for k, v in r["categories"].items(): print("  %s: %s" % (k, format(v["observations"], ",")))' "$OUT"
[[ -n ${NO_PUSH:-} ]] && exit 0
cd "$REPO"
if ! git diff --quiet -- "$OUT" || ! git ls-files --error-unmatch "$OUT" >/dev/null 2>&1; then
  AUTHOR=$(git log -1 --format='%an'); MAIL=$(git log -1 --format='%ae')
  git add "$OUT"
  git -c user.name="$AUTHOR" -c user.email="$MAIL" commit -q -m "Phase 2A historical coverage and sufficiency report

Metadata only: category manifests, counts, coverage dates and diagnostic sufficiency of the
integrated historical tree. Observations stay outside Git.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
fi
# Push whenever local commits are not yet on the remote, so a failed push is retried even if the report is unchanged.
git fetch -q origin research-validation-v2
if [[ $(git rev-list --count origin/research-validation-v2..HEAD) -gt 0 ]]; then
  git merge-base --is-ancestor origin/research-validation-v2 HEAD || { echo "remote moved; rebase needed before push" >&2; exit 1; }
  git push origin HEAD:refs/heads/research-validation-v2
fi
echo "local $(git rev-parse HEAD); remote $(git ls-remote origin refs/heads/research-validation-v2 | cut -c1-40)"
