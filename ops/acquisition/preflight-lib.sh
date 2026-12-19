# Shared definitions for stage0.sh, preflight.sh and run-batch.sh. Sourced, never executed; defines only.
# Regression tests: autotrader/tests/test_acquisition_preflight.py.

# Worker confinement. preflight.sh verifies exactly the properties run-batch.sh runs the worker with.
WORKER_CONFINE=(--working-directory=/
  --property=ProtectSystem=strict --property=ProtectHome=yes --property=PrivateTmp=yes --property=NoNewPrivileges=yes
  --property=InaccessiblePaths=-/mnt --property=InaccessiblePaths=-/run/WSL
  --property=InaccessiblePaths=-/var/lib/vibe-acq/published --property=InaccessiblePaths=-/root
  --property=ProtectKernelTunables=yes --property=ProtectControlGroups=yes --property=RestrictAddressFamilies=AF_INET)

# Egress probe, run inside a unit: a TCP connect (3 s timeout), then one empty UDP datagram to the same destination.
# Prints "tcp=<CONNECTED|ERRNO-NAME> udp=<SENT|ERRNO-NAME>".
EGRESS_PROBE='import errno, socket, sys
host, port = sys.argv[1], int(sys.argv[2])
name = lambda n: errno.errorcode.get(n, str(n))
t = socket.socket(); t.settimeout(3); r = t.connect_ex((host, port)); t.close()
u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    u.sendto(b"", (host, port)); us = "SENT"
except OSError as e:
    us = name(e.errno)
print("tcp=" + (name(r) if r else "CONNECTED") + " udp=" + us)'

# Loopback canary: counts accepted TCP connections into $2 (atomically replaced), answers HTTP 200 for the host check.
CANARY='import os, socket, sys
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(16)
def put(n):
    with open(sys.argv[2] + ".tmp", "w") as f: f.write(str(n))
    os.replace(sys.argv[2] + ".tmp", sys.argv[2])
n = 0; put(n)
while True:
    c, _ = s.accept(); n += 1; put(n)
    c.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 0\r\n\r\n"); c.close()'

# systemd IPAddressDeny= attaches cgroup_skb egress/ingress programs. A dropped egress packet returns -EPERM from
# ip_finish_output. udp_sendmsg propagates it synchronously (EPERM). tcp_connect ignores every transmit error except
# ECONNREFUSED and retransmits the SYN, so a denied TCP connect ends in the probe's timeout (EAGAIN), never EPERM.
# A timeout alone is not proof of denial, so a destination counts as kernel-denied only when ALL hold:
#   1. TCP did not connect, and failed by discard (timeout) or local refusal: no RST, no routing error;
#   2. the UDP datagram to the same destination was refused synchronously with EPERM;
#   3. the differential control (same uid, same confinement, same destination, destination allowed) connects and sends.
egress_denied(){ [[ $1 =~ ^tcp=(EAGAIN|ETIMEDOUT|EPERM|EACCES)\ udp=EPERM$ && $2 == "tcp=CONNECTED udp=SENT" ]]; }
egress_allowed(){ [[ $1 == "tcp=CONNECTED udp=SENT" ]]; }

# Filesystem probe, run inside the confined unit. Arguments are KIND:PATH, where KIND is
#   deny  the path must be unreadable (EACCES/EPERM);       home  must be unreadable or empty (ProtectHome=yes|tmpfs);
#   rw    a file must be creatable and removable;           ro    a file must not be creatable (EROFS/EACCES/EPERM).
# Prints "KIND PATH VERDICT" per argument and "probe complete" last. Any other error prints ERROR, and an uncaught
# exception omits "probe complete"; both fail.
FS_PROBE='import errno, os, sys
DENIED = {errno.EACCES, errno.EPERM}
def deny(p):
    try:
        if os.path.isdir(p): os.listdir(p)
        else: open(p, "rb").close()
        return "READABLE"
    except OSError as e:
        return "denied" if e.errno in DENIED else "ERROR %d" % e.errno
def home(p):
    try:
        return "empty" if not os.listdir(p) else "READABLE"
    except OSError as e:
        return "denied" if e.errno in DENIED else "ERROR %d" % e.errno
def rw(p):
    try:
        with open(p, "x") as f: f.write("x")
        os.remove(p); return "writable"
    except OSError as e:
        return "ERROR %d" % e.errno
def ro(p):
    try:
        open(p, "x").close(); os.remove(p); return "WRITABLE"
    except OSError as e:
        return "read-only" if e.errno in DENIED | {errno.EROFS} else "ERROR %d" % e.errno
for arg in sys.argv[1:]:
    kind, path = arg.split(":", 1)
    print(kind, path, {"deny": deny, "home": home, "rw": rw, "ro": ro}[kind](path))
print("probe complete")'

# $1 probe output, then the KIND:PATH arguments it was given. True only if every argument has its required verdict,
# nothing is READABLE, WRITABLE or ERROR, and the probe completed.
fs_confined(){
  local out=$1 a k p; shift
  (( $# )) && grep -qxF 'probe complete' <<<"$out" || return 1
  ! grep -qE ' (READABLE|WRITABLE|ERROR)( |$)' <<<"$out" || return 1
  for a in "$@"; do
    k=${a%%:*}; p=${a#*:}
    case $k in
      deny) grep -qxF "deny $p denied" <<<"$out" ;;
      home) grep -qxF "home $p denied" <<<"$out" || grep -qxF "home $p empty" <<<"$out" ;;
      rw)   grep -qxF "rw $p writable" <<<"$out" ;;
      ro)   grep -qxF "ro $p read-only" <<<"$out" ;;
      *)    false ;;
    esac || return 1
  done
}

# Ancestors of $1 (itself included, up to /): real directories, root-owned, not group/other-writable.
# Prints one line per defect; no output means verified.
ancestor_findings(){
  local a=$1
  while :; do
    if [[ -L $a || ! -d $a ]]; then echo "ancestor-not-directory $a"
    elif [[ $(stat -c %u "$a") != 0 ]] || (( 0$(stat -c %a "$a") & 022 )); then echo "ancestor-unsafe $(stat -c '%U %a' "$a") $a"
    fi
    [[ $a == / ]] && break
    a=$(dirname "$a")
  done
}

# Release tree $1. Symlink permission bits are always 0777 and never consulted by Linux, so symlinks are checked
# for ownership and for resolving inside the release instead of for mode. Prints one line per defect.
release_findings(){
  local rel=$1 l t
  find "$rel" ! -type l \( ! -uid 0 -o ! -gid 0 -o -perm /022 -o -perm /6000 \) -printf 'unsafe-mode-or-owner %u:%g %m %p\n'
  find "$rel" ! -type f ! -type d ! -type l -printf 'special-file %y %p\n'
  find "$rel" -type l \( ! -uid 0 -o ! -gid 0 \) -printf 'symlink-owner %u:%g %p\n'
  while IFS= read -r -d '' l; do
    t=$(readlink -f -- "$l")
    [[ $t == "$rel"/* ]] || echo "symlink-escapes $l -> $t"
  done < <(find "$rel" -type l -print0)
  /usr/bin/python3 -I -B -c 'import os, sys
for d, dirs, files in os.walk(sys.argv[1]):
    for n in [d] + [os.path.join(d, x) for x in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]]:
        try: names = os.listxattr(n, follow_symlinks=False)
        except OSError as e: print("xattr-error", e.errno, n); continue
        for x in names:
            if x.startswith(("system.posix_acl", "security.capability")): print("xattr", x, n)' "$rel"
}

# Runtime digest: every regular file's content and every symlink's target, excluding the two install markers.
release_digest(){
  ( cd "$1" && {
      find . -type f ! -path ./.complete ! -path ./RUNTIME_DIGEST -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum
      find . -type l -printf '%p -> %l\n' | LC_ALL=C sort
    } | sha256sum | cut -c1-64 )
}
