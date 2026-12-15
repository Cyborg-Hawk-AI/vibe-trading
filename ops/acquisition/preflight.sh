#!/usr/bin/env bash
# Provision the confined worker and record a root-owned preflight receipt.
# Run by stage0.sh, or again by the operator:  sudo bash /opt/vibe-acq/current/src/ops/acquisition/preflight.sh <STORE_MIB>
# Writes only root-owned paths outside the release. The receipt is required by run-batch.sh (fail closed).
# Root never lets the release interpreter write bytecode (-B): the release tree must stay byte-identical to install.
set -euo pipefail
umask 022
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 2; }
STORE_MIB=${1:?store size in MiB}
REL=$(readlink -f /opt/vibe-acq/current); PY=$REL/python/bin/python3.12; COMMIT=$(cat "$REL/RELEASE")
[[ $REL == /opt/vibe-acq/releases/$COMMIT && -e $REL/.complete ]]
W=vibe-acq; STORE=/var/lib/vibe-acq/store; IMG=/var/lib/vibe-acq/store.img; RCPT=/var/lib/vibe-acq/receipts
DEV=$(getent passwd 1000 | cut -d: -f1)
TS=$(date -u +%Y%m%dT%H%M%SZ); LOG=/var/log/vibe-acq/preflight-$TS.log
rm -f "$RCPT/latest.json"   # until this run writes its receipt, no earlier pass remains valid
exec > >(tee "$LOG") 2>&1
declare -A R; FAIL=0
# Receipt: written by the system interpreter (root-owned, outside the release), so a failed release is never run.
finish(){
  STATUS=$([[ $FAIL == 0 ]] && echo pass || echo fail)
  RESULTS=$(for k in "${!R[@]}"; do printf '%s=%s\n' "$k" "${R[$k]}"; done | sort)
  env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -I -B - "$RCPT/preflight-$TS.json" "$STATUS" "$COMMIT" "$STORE_MIB" "${PROBE_IP:-unresolved}" "$LOG" "$RESULTS" "${DIGEST:-unverified}" <<'EOF'
import hashlib, json, os, platform, sys
from datetime import UTC, datetime
path, status, commit, mib, probe, log, results, digest = sys.argv[1:]
receipt = {"schema": 2, "status": status, "release": commit, "runtime_digest": digest, "store_mib": int(mib),
           "probe_destination": probe, "kernel": platform.release(),
           "recorded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "results": dict(line.split("=") for line in results.splitlines()),
           "log_sha256": hashlib.sha256(open(log, "rb").read()).hexdigest()}
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
with os.fdopen(fd, "w") as out:
    json.dump(receipt, out, indent=1, sort_keys=True)
EOF
  ln -sfn "preflight-$TS.json" "$RCPT/.latest.tmp" && mv -T "$RCPT/.latest.tmp" "$RCPT/latest.json"
  echo "== preflight $STATUS; receipt $RCPT/preflight-$TS.json"
  exit $FAIL
}
check(){ local name=$1; shift; if "$@"; then R[$name]=pass; echo "PASS $name"; else R[$name]=fail; FAIL=1; echo "FAIL $name"; fi; }
# Root-protection of a file and every ancestor (stat/dirname via the secure PATH), checked before root sources it.
lib_trusted(){ local p=$1; [[ -f $p && ! -L $p ]] || return 1; while :; do
  [[ ! -L $p && $(stat -c %u "$p") == 0 ]] && (( (0$(stat -c %a "$p") & 022) == 0 )) || return 1
  [[ $p == / ]] && return 0; p=$(dirname "$p"); done; }
LIB=$REL/src/ops/acquisition/preflight-lib.sh
lib_trusted "$LIB" || { R[K_release_root_owned]=fail; FAIL=1; echo "FAIL K_release_root_owned: $LIB or an ancestor is not root-protected"; finish; }
. "$LIB"

echo "== host"; date -u +%FT%TZ; uname -r; echo "pid1=$(ps -p 1 -o comm=) cgroup=$(stat -fc %T /sys/fs/cgroup)"
check systemd_pid1 test "$(ps -p 1 -o comm=)" = systemd
check cgroup2 test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs

echo "== release ownership and integrity (before the release interpreter runs)"
KF=$(ancestor_findings "$REL"; release_findings "$REL"); [[ -z $KF ]] || echo "$KF" | head -20
check K_release_root_owned test -z "$KF"
DIGEST=$(release_digest "$REL"); RECORDED=$(cat "$REL/RUNTIME_DIGEST" 2>/dev/null || echo absent)
echo "runtime digest $DIGEST, recorded at install $RECORDED"
check L_release_integrity test "$DIGEST" = "$RECORDED"
[[ ${R[K_release_root_owned]} == pass && ${R[L_release_integrity]} == pass ]] \
  || { echo "Release unverified: not executing it. Remove it deliberately and rerun stage0."; finish; }

PROBE_IP=$(getent ahostsv4 home.treasury.gov | awk 'NR==1{print $1}')
OTHER_IP=1.1.1.1
echo "probe destination home.treasury.gov -> $PROBE_IP; other public address $OTHER_IP"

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

# Every worker probe runs under the production confinement (WORKER_CONFINE), with the probe varying only the egress allow-list.
unit(){ systemd-run --quiet --wait --pipe --collect --uid="$W" --gid="$W" "${WORKER_CONFINE[@]}" "$@"; }
egress(){ unit --property=IPAddressDeny=any --property=IPAddressAllow="$1/32" "$PY" -I -B -c "$EGRESS_PROBE" "$2" "$3" || true; }

echo "== kernel egress enforcement (system manager, uid $(id -u $W)); evidence model in preflight-lib.sh"
CAN=$(mktemp -d); CNT=$CAN/accepts
/usr/bin/python3 -I -B -c "$CANARY" 18082 "$CNT" & CP=$!
trap 'kill $CP 2>/dev/null || true; rm -rf "$CAN"' EXIT
for _ in $(seq 50); do [[ -s $CNT ]] && break; sleep 0.1; done
accepts(){ sleep 0.5; cat "$CNT" 2>/dev/null || echo canary-down; }
A=$(curl --noproxy '*' -fsS -o /dev/null -w '%{http_code}' http://127.0.0.1:18082/ || true)
N0=$(accepts)
B=$(egress "$PROBE_IP" 127.0.0.1 18082);   N1=$(accepts)
C=$(egress 127.0.0.1 127.0.0.1 18082);     N2=$(accepts)
D=$(egress "$PROBE_IP" "$PROBE_IP" 443)
E=$(egress "$PROBE_IP" "$OTHER_IP" 443)
EC=$(egress "$OTHER_IP" "$OTHER_IP" 443)
echo "A host->canary $A | canary accepts before/after B/after C: $N0/$N1/$N2"
echo "B worker->canary, loopback not allowed: $B | C control, loopback allowed: $C"
echo "D worker->$PROBE_IP:443 allowed: $D"
echo "E worker->$OTHER_IP:443 not allowed: $E | E control, $OTHER_IP allowed: $EC"
check A_canary_live test "$A" = 200
loopback_denied(){ egress_denied "$B" "$C" && [[ $N0 =~ ^[0-9]+$ && $N1 == "$N0" ]]; }   # and the canary saw no connection
loopback_control(){ egress_allowed "$C" && [[ $N1 =~ ^[0-9]+$ && $N2 =~ ^[0-9]+$ ]] && (( N2 > N1 )); }
check B_loopback_denied_by_kernel loopback_denied
check C_same_uid_control_connects loopback_control
check D_approved_destination_reachable egress_allowed "$D"
check E_other_public_ip_denied egress_denied "$E" "$EC"
check E_control_connects_when_allowed egress_allowed "$EC"
F=$(systemd-run --quiet --wait --pipe --collect --uid="$DEV" --gid="$DEV" --property=PrivateNetwork=yes \
    /bin/sh -c 'ip -4 route show; ip -6 route show; python3 -I -B -c "$1" 1.1.1.1 443' sh "$EGRESS_PROBE" || true)
echo "F research netns: $F"
check F_research_netns_no_route bash -c '! grep -qE "default|CONNECTED|SENT" <<<"$0"' "$F"

echo "== filesystem confinement and runtime"
FS_ARGS=(home:/home rw:$STORE/.preflight-w)
for p in /mnt/c /run/WSL /root /var/lib/vibe-acq/published /etc/vibe-acq/credentials \
         "/home/$DEV" "/home/$DEV/.config/vibe-trading/credentials.env"; do
  [[ -e $p ]] && FS_ARGS+=("deny:$p")
done
for p in /opt/vibe-acq "$REL" /etc/vibe-acq /var/lib/vibe-acq/receipts; do FS_ARGS+=("ro:$p/.preflight-w"); done
for a in "${FS_ARGS[@]}"; do [[ $a == rw:* || $a == ro:* ]] && rm -rf -- "${a#*:}"; done  # interrupted run
G=$(unit --property=ReadWritePaths=$STORE --property=RequiresMountsFor=$STORE "$PY" -I -B -c "$FS_PROBE" "${FS_ARGS[@]}" || true)
echo "$G"
check G_worker_confined fs_confined "$G" "${FS_ARGS[@]}"
H=$(unit /usr/bin/env -i PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 "$PY" -I -B -c \
    'import autotrader.acquisition_batch, autotrader.data; print("runtime import ok")' || true)
check H_runtime_imports test "$H" = "runtime import ok"
check I_developer_denied_store bash -c '! sudo -u "$0" ls "$1" >/dev/null 2>&1' "$DEV" "$STORE"
check J_developer_cannot_write_release bash -c '! sudo -u "$0" touch "$1/.w" 2>/dev/null' "$DEV" "$REL"
AFTER=$(release_digest "$REL")
check L2_release_unchanged_by_preflight test "$AFTER" = "$DIGEST"

finish
