#!/usr/bin/env bash
# Stage 0: install a verified, root-owned acquisition release, then run the OS preflight.
# Operator only. Root never executes developer-writable files: this script is extracted by
# root from a commit whose hash the operator obtained from the approval package.
#
#   sudo install -d -m 0755 /opt/vibe-acq
#   sudo git init --bare /opt/vibe-acq/repo.git
#   sudo git -C /opt/vibe-acq/repo.git fetch <BUNDLE-or-GitHub-URL> <REF>
#   sudo git -C /opt/vibe-acq/repo.git show <COMMIT>:ops/acquisition/stage0.sh | sudo tee /root/stage0.sh >/dev/null
#   (read /root/stage0.sh)
#   sudo bash /root/stage0.sh <COMMIT> <STORE_MIB>
set -euo pipefail
umask 022
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 2; }
COMMIT=${1:?commit}; STORE_MIB=${2:?store size in MiB}
[[ $COMMIT =~ ^[0-9a-f]{40}$ ]] || { echo "Full 40-hex commit required" >&2; exit 2; }
[[ $STORE_MIB =~ ^[0-9]+$ ]] && (( STORE_MIB >= 64 && STORE_MIB <= 1048576 )) || { echo "STORE_MIB 64..1048576" >&2; exit 2; }
BASE=/opt/vibe-acq; REPO=$BASE/repo.git; REL=$BASE/releases/$COMMIT
PBS_URL=https://github.com/astral-sh/python-build-standalone/releases/download/20260825/cpython-3.12.14%2B20260825-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz
PBS_SHA256=7ce4a71285d913955a76053cc7605ea96da8ecada54dba9cf395245961816421

for p in "$BASE" "$REPO"; do
  [[ -d $p && ! -L $p && $(stat -c %u "$p") == 0 && $(( 0$(stat -c %a "$p") & 022 )) == 0 ]] \
    || { echo "$p must be a root-owned directory not writable by others" >&2; exit 1; }
done
git -C "$REPO" cat-file -e "$COMMIT^{commit}"
git -C "$REPO" fsck --no-progress --no-dangling
install -d -m 0755 "$BASE/releases" /var/lib/vibe-acq /var/lib/vibe-acq/receipts /var/log/vibe-acq

if [[ ! -e $REL/.complete ]]; then
  T=$(mktemp -d "$BASE/.stage.XXXXXX")
  trap 'rm -rf "$T"' EXIT
  install -d -m 0755 "$T/src"
  git -C "$REPO" archive --format=tar "$COMMIT" autotrader agent ops \
    | tar -x -C "$T/src" --no-same-owner --exclude=autotrader/tests --exclude=agent/tests
  curl -fsSL --proto =https --proto-redir =https --max-redirs 3 --max-time 600 -o "$T/pbs.tgz" "$PBS_URL"
  echo "$PBS_SHA256  $T/pbs.tgz" | sha256sum -c -
  tar -xzf "$T/pbs.tgz" -C "$T" --no-same-owner python
  rm "$T/pbs.tgz"
  env -i PATH=/usr/bin:/bin HOME=/root "$T/python/bin/python3.12" -I -m pip install --no-cache-dir \
    --disable-pip-version-check --require-hashes --no-deps --only-binary=:all: \
    -r "$T/src/ops/acquisition/worker-requirements.txt"
  echo "$REL/src" > "$T/python/lib/python3.12/site-packages/vibe-acq.pth"
  echo "$COMMIT" > "$T/RELEASE"
  chown -R root:root "$T"; chmod -R go-w,a+rX "$T"
  . "$T/src/ops/acquisition/preflight-lib.sh"
  release_digest "$T" > "$T/RUNTIME_DIGEST"; chmod 0644 "$T/RUNTIME_DIGEST"
  mv "$T" "$REL"; trap - EXIT
  touch "$REL/.complete"
fi
[[ $(cat "$REL/RELEASE") == "$COMMIT" ]]
# Root-protection of a file and every ancestor (stat/dirname via the secure PATH), checked before root sources it.
lib_trusted(){ local p=$1; [[ -f $p && ! -L $p ]] || return 1; while :; do
  [[ ! -L $p && $(stat -c %u "$p") == 0 ]] && (( (0$(stat -c %a "$p") & 022) == 0 )) || return 1
  [[ $p == / ]] && return 0; p=$(dirname "$p"); done; }
lib_trusted "$REL/src/ops/acquisition/preflight-lib.sh" || { echo "preflight-lib.sh or an ancestor is not root-protected" >&2; exit 1; }
. "$REL/src/ops/acquisition/preflight-lib.sh"
DIGEST=$(release_digest "$REL")
[[ -f $REL/RUNTIME_DIGEST && $(cat "$REL/RUNTIME_DIGEST") == "$DIGEST" ]] || {
  echo "$REL differs from its install-time digest (or predates it). Inspect it, then remove it deliberately to rebuild." >&2; exit 1; }
ln -sfn "$REL" "$BASE/.current.tmp" && mv -T "$BASE/.current.tmp" "$BASE/current"
echo "release $COMMIT runtime digest $DIGEST (matches install)"
exec bash "$REL/src/ops/acquisition/preflight.sh" "$STORE_MIB"
