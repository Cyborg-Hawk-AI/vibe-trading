#!/usr/bin/env bash
# Provision the confined worker and record a root-owned preflight receipt.
# Run by stage0.sh, or again by the operator:  sudo bash /opt/vibe-acq/current/src/ops/acquisition/preflight.sh <STORE_MIB>
# Writes only root-owned paths. The receipt is required by run-batch.sh (fail closed).
set -euo pipefail
umask 022
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 2; }
STORE_MIB=${1:?store size in MiB}
REL=$(readlink -f /opt/vibe-acq/current); PY=$REL/python/bin/python3.12; COMMIT=$(cat "$REL/RELEASE")
[[ $REL == /opt/vibe-acq/releases/$COMMIT && -e $REL/.complete ]]
W=vibe-acq; STORE=/var/lib/vibe-acq/store; IMG=/var/lib/vibe-acq/store.img; RCPT=/var/lib/vibe-acq/receipts
DEV=$(getent passwd 1000 | cut -d: -f1)
TS=$(date -u +%Y%m%dT%H%M%SZ); LOG=/var/log/vibe-acq/preflight-$TS.log
exec > >(tee "$LOG") 2>&1
declare -A R; FAIL=0
check(){ local name=$1; shift; if "$@"; then R[$name]=pass; echo "PASS $name"; else R[$name]=fail; FAIL=1; echo "FAIL $name"; fi; }

echo "== host"; date -u +%FT%TZ; uname -r; echo "pid1=$(ps -p 1 -o comm=) cgroup=$(stat -fc %T /sys/fs/cgroup)"
check systemd_pid1 test "$(ps -p 1 -o comm=)" = systemd
check cgroup2 test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs
PROBE_IP=$(getent ahostsv4 home.treasury.gov | awk 'NR==1{print $1}')
echo "probe destination home.treasury.gov -> $PROBE_IP"

echo "== worker identity and storage ($STORE_MIB MiB)"
id -u "$W" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$W"
for d in /etc/vibe-acq /etc/vibe-acq/batches /var/lib/vibe-acq/published /var/lib/vibe-acq/approvals; do install -d -o root -g root -m 0755 "$d"; done
if [[ -e $IMG ]]; then
  [[ $(stat -c %s "$IMG") == $(( STORE_MIB * 1048576 )) ]] || { echo "Existing $IMG has a different size; resize deliberately" >&2; exit 1; }
else
  fallocate -l "${STORE_MIB}M" "$IMG"; chmod 0600 "$IMG"; mkfs.ext4 -q -m 0 "$IMG"
fi
install -d -m 0700 "$STORE"
mountpoint -q "$STORE" || mount -o loop,nodev,nosuid,noexec "$IMG" "$STORE"
chown "$W:$W" "$STORE"; chmod 0700 "$STORE"
df -B1 --output=size,avail "$STORE" | tail -1

PROBE='import errno,socket,sys
s=socket.socket(); s.settimeout(3); r=s.connect_ex((sys.argv[1],int(sys.argv[2]))); print(errno.errorcode.get(r,r) if r else "CONNECTED")'
CONFINE=(--property=ProtectSystem=strict --property=ProtectHome=yes --property=PrivateTmp=yes
         --property=NoNewPrivileges=yes --property=InaccessiblePaths=-/mnt --property=InaccessiblePaths=-/run/WSL
         --property=ProtectKernelTunables=yes --property=ProtectControlGroups=yes)
unit(){ systemd-run --quiet --wait --pipe --collect --uid="$W" --gid="$W" "$@"; }

echo "== kernel egress enforcement (system manager, uid $(id -u $W))"
CAN=$(mktemp -d); python3 -m http.server --bind 127.0.0.1 --directory "$CAN" 18082 >/dev/null 2>&1 & CP=$!
trap 'kill $CP 2>/dev/null || true; rm -rf "$CAN"' EXIT; sleep 1
A=$(curl --noproxy '*' -fsS -o /dev/null -w '%{http_code}' http://127.0.0.1:18082/ || true)
B=$(unit --property=IPAddressDeny=any --property=IPAddressAllow=$PROBE_IP/32 "$PY" -I -c "$PROBE" 127.0.0.1 18082 || true)
C=$(unit --property=IPAddressDeny=any --property=IPAddressAllow=127.0.0.1/32 "$PY" -I -c "$PROBE" 127.0.0.1 18082 || true)
D=$(unit --property=IPAddressDeny=any --property=IPAddressAllow=$PROBE_IP/32 "$PY" -I -c "$PROBE" "$PROBE_IP" 443 || true)
E=$(unit --property=IPAddressDeny=any --property=IPAddressAllow=$PROBE_IP/32 "$PY" -I -c "$PROBE" 1.1.1.1 443 || true)
echo "A host->canary $A | B worker->canary(deny) $B | C control(allow lo) $C | D worker->$PROBE_IP:443 $D | E worker->1.1.1.1 $E"
check A_canary_live test "$A" = 200
check B_loopback_denied_by_kernel bash -c '[[ $0 == EPERM || $0 == EACCES ]]' "$B"
check C_same_uid_control_connects test "$C" = CONNECTED
check D_approved_destination_reachable test "$D" = CONNECTED
check E_other_public_ip_denied bash -c '[[ $0 == EPERM || $0 == EACCES ]]' "$E"
F=$(systemd-run --quiet --wait --pipe --collect --uid="$DEV" --gid="$DEV" --property=PrivateNetwork=yes \
    /bin/sh -c 'ip -4 route show; ip -6 route show; python3 -I -c "$1" 1.1.1.1 443' sh "$PROBE" || true)
echo "F research netns: $F"
check F_research_netns_no_route bash -c '! grep -qE "default|CONNECTED" <<<"$0"' "$F"

echo "== filesystem confinement and runtime"
G=$(unit "${CONFINE[@]}" --property=ReadWritePaths=$STORE "$PY" -I -c '
import os
for p in ["/mnt/c", "/run/WSL", "/root"]:
    try: os.listdir(p); print(p, "READABLE")
    except OSError as e: print(p, "denied", e.errno)
print("/home", "READABLE" if os.path.isdir("/home") and os.listdir("/home") else "empty")
open("/var/lib/vibe-acq/store/.w", "w").write("x"); os.remove("/var/lib/vibe-acq/store/.w"); print("store writable")
for p in ["/opt/vibe-acq/.w", "/etc/vibe-acq/.w", "/var/lib/vibe-acq/receipts/.w"]:
    try: open(p, "w"); print(p, "WRITABLE")
    except OSError: print(p, "read-only")' || true)
echo "$G"
check G_worker_confined bash -c '! grep -qE "READABLE|WRITABLE" <<<"$0" && grep -q "store writable" <<<"$0"' "$G"
H=$(unit "${CONFINE[@]}" /usr/bin/env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 "$PY" -I -c \
    'import autotrader.acquisition_batch, autotrader.data; print("runtime import ok")' || true)
check H_runtime_imports test "$H" = "runtime import ok"
check I_developer_denied_store bash -c '! sudo -u "$0" ls "$1" >/dev/null 2>&1' "$DEV" "$STORE"
check J_developer_cannot_write_release bash -c '! sudo -u "$0" touch "$1/.w" 2>/dev/null' "$DEV" "$REL"
check K_release_root_owned bash -c '[[ -z $(find "$0" \( ! -uid 0 -o -perm /022 \) -print -quit) ]]' "$REL"

STATUS=$([[ $FAIL == 0 ]] && echo pass || echo fail)
RESULTS=$(for k in "${!R[@]}"; do printf '%s=%s\n' "$k" "${R[$k]}"; done | sort)
"$PY" -I - "$RCPT/preflight-$TS.json" "$STATUS" "$COMMIT" "$STORE_MIB" "$PROBE_IP" "$LOG" "$RESULTS" <<'EOF'
import hashlib, json, os, platform, sys
from datetime import UTC, datetime
path, status, commit, mib, probe, log, results = sys.argv[1:]
receipt = {"schema": 1, "status": status, "release": commit, "store_mib": int(mib), "probe_destination": probe,
           "kernel": platform.release(), "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "results": dict(line.split("=") for line in results.splitlines()),
           "log_sha256": hashlib.sha256(open(log, "rb").read()).hexdigest()}
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
with os.fdopen(fd, "w") as out:
    json.dump(receipt, out, indent=1, sort_keys=True)
EOF
ln -sfn "preflight-$TS.json" "$RCPT/.latest.tmp" && mv -T "$RCPT/.latest.tmp" "$RCPT/latest.json"
echo "== preflight $STATUS; receipt $RCPT/preflight-$TS.json"
exit $FAIL
