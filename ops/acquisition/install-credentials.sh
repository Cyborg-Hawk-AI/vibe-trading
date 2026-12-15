#!/usr/bin/env bash
# Store provider credentials from YOUR shell environment as root-only files for the confined worker.
#   bash ops/acquisition/install-credentials.sh        (uses sudo; prints names only, never values)
# The worker receives them through systemd LoadCredential at run time; they never enter permits, manifests or Git.
set -euo pipefail
sudo install -d -o root -g root -m 0700 /etc/vibe-acq/credentials
put() {  # $1 file name, $2 environment variable
  local value=${!2:-}
  if [[ -z $value ]]; then echo "skip $1: \$$2 is not set"; return; fi
  [[ $value =~ ^[A-Za-z0-9_-]{8,128}$ ]] || { echo "skip $1: \$$2 has an unexpected format"; return; }
  printf '%s' "$value" | sudo install -o root -g root -m 0600 /dev/stdin "/etc/vibe-acq/credentials/$1"
  echo "stored $1"
}
put databento DATABENTO_API_KEY
put alpaca-key-id APCA_API_KEY_ID
put alpaca-secret APCA_API_SECRET_KEY
put bea BEA_API_KEY
