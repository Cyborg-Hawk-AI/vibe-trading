#!/usr/bin/env bash
# Install the read-only live market-data recorder from an already verified acquisition release.
# Operator only, after stage0.sh:   sudo bash /opt/vibe-acq/current/src/ops/marketdata/install.sh
# Separate identity (vibe-md), runtime (/opt/vibe-md/<commit>) and store (/var/lib/vibe-md). No credentials.
set -euo pipefail
umask 022
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 2; }
REL=$(readlink -f /opt/vibe-acq/current); COMMIT=$(cat "$REL/RELEASE")
[[ $REL == /opt/vibe-acq/releases/$COMMIT && -e $REL/.complete ]]
DST=/opt/vibe-md/$COMMIT
if [[ ! -e $DST/.complete ]]; then
  install -d -m 0755 /opt/vibe-md
  T=$(mktemp -d /opt/vibe-md/.stage.XXXXXX); trap 'rm -rf "$T"' EXIT
  cp -a "$REL/python" "$T/python"
  install -d -m 0755 "$T/src"
  git -C /opt/vibe-acq/repo.git archive --format=tar "$COMMIT" marketdata_live | tar -x -C "$T/src" --no-same-owner --exclude=marketdata_live/tests
  rm -f "$T/python/lib/python3.12/site-packages/vibe-acq.pth"
  echo "$DST/src" > "$T/python/lib/python3.12/site-packages/vibe-md.pth"
  env -i PATH=/usr/bin:/bin HOME=/root "$T/python/bin/python3.12" -I -m pip install --no-cache-dir --disable-pip-version-check \
    --require-hashes --no-deps --only-binary=:all: -r "$REL/src/ops/marketdata/requirements.txt"
  chown -R root:root "$T"; chmod -R go-w,a+rX "$T"; mv "$T" "$DST"; trap - EXIT; touch "$DST/.complete"
fi
ln -sfn "$DST" /opt/vibe-md/.current.tmp && mv -T /opt/vibe-md/.current.tmp /opt/vibe-md/current
id -u vibe-md >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin vibe-md
install -d -o vibe-md -g vibe-md -m 0750 /var/lib/vibe-md
install -d -o root -g root -m 0755 /etc/vibe-md
install -o root -g root -m 0644 "$REL/src/ops/marketdata/vibe-md-kraken.service" "$REL/src/ops/marketdata/vibe-md-kraken.timer" /etc/systemd/system/
systemctl daemon-reload
"$DST/python/bin/python3.12" -I -c 'import marketdata_live.recorder, websockets, pyarrow; print("recorder runtime ok")'
echo "Installed. Approve a policy by copying it, reviewed, to /etc/vibe-md/policy.json (root, 0644)."
echo "Bounded run:  sudo systemctl start vibe-md-kraken.service"
echo "Continuous:   sudo systemctl enable --now vibe-md-kraken.timer   (only after owner authorization)"
