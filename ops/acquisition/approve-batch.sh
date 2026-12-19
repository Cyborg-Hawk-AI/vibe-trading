#!/usr/bin/env bash
# DEVELOPMENT-ACQUISITION APPROVER. Not holdout custody.
#   sudo bash /opt/vibe-acq/current/src/ops/acquisition/approve-batch.sh <proposal.json> [expiry-days, default 7]
# The proposal is untrusted data. It is copied without following links, re-validated by the
# root-owned release, its fixed-object identities are observed under worker confinement, and
# nothing is signed until the approver types the exact approval phrase. The Ed25519 private key
# stays in /root/vibe-dev-acq-signing (0700); for stronger isolation sign permit.canonical.json
# on an offline machine and place the signature file in the batch directory when prompted.
set -euo pipefail
umask 077
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 2; }
SRC=${1:?proposal path}; DAYS=${2:-7}
[[ $DAYS =~ ^[0-9]+$ ]] && (( DAYS >= 1 && DAYS <= 30 )) || { echo "expiry 1..30 days" >&2; exit 2; }
REL=$(readlink -f /opt/vibe-acq/current); PY=$REL/python/bin/python3.12; COMMIT=$(cat "$REL/RELEASE")
# Root-protection of a file and every ancestor (stat/dirname via the secure PATH), checked before root sources it.
lib_trusted(){ local p=$1; [[ -f $p && ! -L $p ]] || return 1; while :; do
  [[ ! -L $p && $(stat -c %u "$p") == 0 ]] && (( (0$(stat -c %a "$p") & 022) == 0 )) || return 1
  [[ $p == / ]] && return 0; p=$(dirname "$p"); done; }
lib_trusted "$REL/src/ops/acquisition/preflight-lib.sh" || { echo "preflight-lib.sh or an ancestor is not root-protected" >&2; exit 1; }
. "$REL/src/ops/acquisition/preflight-lib.sh"
[[ -f $REL/RUNTIME_DIGEST && $(cat "$REL/RUNTIME_DIGEST") == "$(release_digest "$REL")" ]] || { echo "$REL differs from its install-time digest" >&2; exit 1; }
RUN=(env -i PATH=/usr/bin:/bin HOME=/nonexistent PYTHONDONTWRITEBYTECODE=1 "$PY" -I -B)
CLI=("${RUN[@]}" -m autotrader.acquisition_batch)
K=/root/vibe-dev-acq-signing; CALLER=vibe-acq-worker; W=vibe-acq
install -d -m 0700 "$K"
[[ $("${RUN[@]}" -c 'import json;r=json.load(open("/var/lib/vibe-acq/receipts/latest.json"));print(r["status"], r["release"])') == "pass $COMMIT" ]] \
  || { echo "No passing preflight receipt for release $COMMIT; run preflight first" >&2; exit 1; }

INCOMING=$(mktemp "$K/incoming.XXXXXX")
"${RUN[@]}" -c '
import os, stat, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW)
info = os.fstat(fd)
if not stat.S_ISREG(info.st_mode) or info.st_size > 64 << 20: sys.exit("proposal must be a regular file under 64 MiB")
open(sys.argv[2], "wb").write(os.read(fd, info.st_size + 1))' "$SRC" "$INCOMING"
BATCH=$("${RUN[@]}" -c 'import json,re,sys; b=json.load(open(sys.argv[1]))["permit"]["batch_id"]; assert re.fullmatch(r"[A-Za-z0-9_-]{1,80}", b); print(b)' "$INCOMING")
WORK=$K/$BATCH
[[ ! -e $WORK && ! -e /etc/vibe-acq/batches/$BATCH.json ]] || { rm -f "$INCOMING"; echo "Batch id $BATCH already used; ids are single-use" >&2; exit 2; }
install -d -m 0700 "$WORK"; mv "$INCOMING" "$WORK/proposal.json"; cd "$WORK"
exec > >(tee approval.log) 2>&1
echo "== approval of $BATCH on release $COMMIT at $(date -u +%FT%TZ)"
EXPIRES=$(date -u -d "+$DAYS days" +%Y-%m-%dT%H:%M:%SZ)
ALLOW=$("${RUN[@]}" -c '
import json, sys, ipaddress
d = json.load(open(sys.argv[1]))["permit"]["destinations"]
ips = sorted({ip for v in d.values() for ip in v})
assert ips and all(ipaddress.IPv4Address(i).is_global for i in ips)
print(" ".join(f"--property=IPAddressAllow={i}/32" for i in ips))' proposal.json)
echo "proposal destinations: $ALLOW"
for host in $("${RUN[@]}" -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["permit"]["destinations"]))' proposal.json); do
  echo "current DNS $host: $(getent ahostsv4 "$host" | awk '{print $1}' | sort -u | tr '\n' ' ')"
done

echo "== observing fixed-object identities under worker confinement"
# shellcheck disable=SC2086
systemd-run --quiet --wait --pipe --collect --uid="$W" --gid="$W" \
  --property=ProtectSystem=strict --property=ProtectHome=yes --property=PrivateTmp=yes --property=NoNewPrivileges=yes \
  --property=InaccessiblePaths=-/mnt --property=InaccessiblePaths=-/run/WSL --property=InaccessiblePaths=-/var/lib/vibe-acq \
  --property=RestrictAddressFamilies=AF_INET --property=IPAddressDeny=any $ALLOW --property=RuntimeMaxSec=7200 \
  /usr/bin/env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 "$PY" -I -B -m autotrader.acquisition_batch resolve \
  --proposal - --caller "$CALLER" --expires "$EXPIRES" < proposal.json > resolved.json
"${CLI[@]}" review --proposal resolved.json | tee summary.txt
"${CLI[@]}" canonical --proposal resolved.json > permit.canonical.json
"${RUN[@]}" -c 'import json,sys; json.dump(json.load(open(sys.argv[1]))["registration"], open(sys.argv[2],"w"))' resolved.json registration.json
echo "permit sha256 $(sha256sum permit.canonical.json | cut -c1-64)"

read -r -p "Type exactly 'APPROVE $BATCH' to sign this batch: " ANSWER
[[ $ANSWER == "APPROVE $BATCH" ]] || { echo "Not approved; nothing signed."; exit 1; }
if [[ ! -f $K/authority-ed25519.pem ]]; then
  read -r -p "No local key. Type 'LOCAL' to create one here, or 'OFFLINE' to sign elsewhere: " MODE
else MODE=LOCAL; fi
if [[ $MODE == LOCAL ]]; then
  [[ -f $K/authority-ed25519.pem ]] || openssl genpkey -algorithm ed25519 -out "$K/authority-ed25519.pem"
  openssl pkey -in "$K/authority-ed25519.pem" -pubout -outform DER | tail -c 32 > "$K/authority.pub.raw"
  openssl pkeyutl -sign -rawin -inkey "$K/authority-ed25519.pem" -in permit.canonical.json -out permit.signature
else
  echo "Sign $WORK/permit.canonical.json offline (openssl pkeyutl -sign -rawin) and place permit.signature and"
  echo "the raw 32-byte public key authority.pub.raw in $WORK, then press Enter."; read -r _
  install -m 0600 "$WORK/authority.pub.raw" "$K/authority.pub.raw"
fi
"${RUN[@]}" -c '
import json, sys
p, s, r = sys.argv[1:4]
plan = {"authorization": {"permit": json.loads(open(p, "rb").read()), "signature": open(s, "rb").read().hex()},
        "registration": json.load(open(r))}
json.dump(plan, open("plan.json", "w"))' permit.canonical.json permit.signature registration.json
"${CLI[@]}" validate --plan plan.json --authority-key "$K/authority.pub.raw" --caller "$CALLER"

PUBHEX=$(od -An -tx1 -v "$K/authority.pub.raw" | tr -d ' \n')
"${RUN[@]}" -c '
import json, sys
print(json.dumps({"uid": int(sys.argv[1]), "caller": sys.argv[2], "authority_public_hex": sys.argv[3],
                  "store": "/var/lib/vibe-acq/store"}, sort_keys=True))' "$(id -u $W)" "$CALLER" "$PUBHEX" > worker.json
if [[ -e /etc/vibe-acq/worker.json ]]; then
  cmp -s worker.json /etc/vibe-acq/worker.json || { echo "Existing worker policy has a different key or identity; refusing to replace" >&2; exit 1; }
else
  install -o root -g root -m 0644 worker.json /etc/vibe-acq/worker.json
fi
install -o root -g root -m 0644 plan.json "/etc/vibe-acq/batches/$BATCH.json"
PUB=/var/lib/vibe-acq/approvals/$BATCH; install -d -o root -g root -m 0755 "$PUB"
for f in plan.json summary.txt approval.log permit.canonical.json "$K/authority.pub.raw"; do install -o root -g root -m 0644 "$f" "$PUB/"; done
(cd "$PUB" && sha256sum ./* > SHA256SUMS && chmod 0444 ./*)
echo "Approved $BATCH. Plan /etc/vibe-acq/batches/$BATCH.json; public evidence $PUB"
echo "Run: sudo bash $REL/src/ops/acquisition/run-batch.sh $BATCH"
