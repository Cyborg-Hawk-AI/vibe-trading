"""Regression tests for the acquisition preflight (ops/acquisition/preflight-lib.sh).

Root causes from the 2026-12-15 WSL2 preflight (receipt preflight-20261215T082152Z, release 66de6e4):
  B/E  systemd IPAddressDeny= drops TCP SYNs in cgroup_skb egress; tcp_connect ignores the -EPERM and times out
       (EAGAIN). The probe expected EPERM. Denial now requires a synchronous UDP EPERM, a differential allowed
       control and, on loopback, a canary that saw no connection. A timeout alone never passes.
  G    ProtectHome=yes makes /home inaccessible (EACCES); the probe listed it outside its try block and aborted.
  K    find -perm /022 matched every symlink (mode 0777, never consulted by Linux).
  L    root ran the release interpreter without -B and wrote a .pyc into the release after install.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
OPS = REPO / "ops" / "acquisition"
LIB = OPS / "preflight-lib.sh"

pytestmark = pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bash"), reason="Linux bash required")


def bash(script: str, *args: str, userns: bool = False) -> subprocess.CompletedProcess:
    cmd = ["bash", "-c", f'set -uo pipefail; . "{LIB}"; {script}', "bash", *args]
    if userns:
        cmd = ["unshare", "-r", *cmd]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=60)


def lib_var(name: str) -> str:
    return bash(f'printf %s "${{{name}}}"').stdout


def userns_available() -> bool:
    return shutil.which("unshare") is not None and subprocess.run(
        ["unshare", "-r", "true"], capture_output=True).returncode == 0


@pytest.mark.parametrize("script", sorted(p.name for p in OPS.glob("*.sh")))
def test_scripts_parse(script):
    assert subprocess.run(["bash", "-n", str(OPS / script)], capture_output=True).returncode == 0


# ---- B/E: kernel egress denial evidence ------------------------------------------------------------------------------
ALLOWED = "tcp=CONNECTED udp=SENT"


@pytest.mark.parametrize("deny,control,expected", [
    ("tcp=EAGAIN udp=EPERM", ALLOWED, True),            # observed on WSL2 6.18 with the cgroup_skb filter
    ("tcp=EPERM udp=EPERM", ALLOWED, True),
    ("tcp=EAGAIN udp=SENT", ALLOWED, False),            # a timeout without the kernel's UDP verdict: blackhole, not proof
    ("EAGAIN", ALLOWED, False),                         # the old single-value result is never accepted
    ("tcp=EAGAIN udp=EPERM", "tcp=EAGAIN udp=SENT", False),   # control cannot reach it either: denial not attributable
    ("tcp=EAGAIN udp=EPERM", "tcp=CONNECTED udp=EPERM", False),
    ("tcp=ECONNREFUSED udp=EPERM", ALLOWED, False),     # RST: the SYN reached a host
    ("tcp=ENETUNREACH udp=EPERM", ALLOWED, False),      # routing failure, not the filter
    ("tcp=CONNECTED udp=EPERM", ALLOWED, False),
    ("tcp=EAGAIN udp=EPERM extra", ALLOWED, False),
])
def test_egress_denied_requires_independent_kernel_evidence(deny, control, expected):
    assert (bash('egress_denied "$1" "$2"', deny, control).returncode == 0) is expected


def test_preflight_requires_differential_controls_and_canary():
    text = (OPS / "preflight.sh").read_text()
    assert 'egress_denied "$B" "$C"' in text and '$N1 == "$N0"' in text and "(( N2 > N1 ))" in text
    assert 'egress_denied "$E" "$EC"' in text and "check E_control_connects_when_allowed" in text
    assert "== EPERM || $0 == EACCES" not in text


def run_probe(*args: str) -> str:
    return subprocess.run([sys.executable, "-I", "-B", "-c", lib_var("EGRESS_PROBE"), *args],
                          capture_output=True, text=True, timeout=30).stdout.strip()


def test_egress_probe_reports_connect_and_send():
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0)); srv.listen(1)
        assert run_probe("127.0.0.1", str(srv.getsockname()[1])) == ALLOWED


def test_egress_probe_reports_refusal_by_name():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    assert re.fullmatch(r"tcp=ECONNREFUSED udp=SENT", run_probe("127.0.0.1", str(port)))


# ---- G: filesystem confinement probe -------------------------------------------------------------------------------
needs_nonroot = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores mode bits")


def fs_probe(*args: str) -> str:
    return subprocess.run([sys.executable, "-I", "-B", "-c", lib_var("FS_PROBE"), *args],
                          capture_output=True, text=True, timeout=30).stdout


def confined(out: str, *args: str) -> bool:
    return bash('fs_confined "$@"', out, *args).returncode == 0


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "home").mkdir(); (tmp_path / "home" / "dev").mkdir()
    (tmp_path / "secret").mkdir(); (tmp_path / "secret" / "f").write_text("x")
    (tmp_path / "open").mkdir(); (tmp_path / "open" / "f").write_text("x")
    (tmp_path / "store").mkdir(); (tmp_path / "ro").mkdir()
    for d in ("home", "secret"):
        (tmp_path / d).chmod(0)
    (tmp_path / "ro").chmod(0o555)
    yield tmp_path
    for d in ("home", "secret", "ro"):
        (tmp_path / d).chmod(0o755)


@needs_nonroot
def test_inaccessible_home_is_confined_not_a_crash(tree):
    """ProtectHome=yes: /home raises EACCES. The old probe aborted here and never checked the rest."""
    args = [f"home:{tree}/home", f"deny:{tree}/secret", f"deny:{tree}/home/dev/credentials.env",
            f"rw:{tree}/store/.w", f"ro:{tree}/ro/.w"]
    out = fs_probe(*args)
    assert out.splitlines()[-1] == "probe complete"
    assert f"home {tree}/home denied" in out and f"deny {tree}/home/dev/credentials.env denied" in out
    assert confined(out, *args)
    assert not (tree / "store" / ".w").exists()


@needs_nonroot
@pytest.mark.parametrize("bad", ["deny:{t}/open", "deny:{t}/open/f", "ro:{t}/store/.w", "deny:{t}/missing", "home:{t}/open"])
def test_any_access_or_unexpected_error_fails(tree, bad):
    args = [f"home:{tree}/home", bad.format(t=tree)]
    assert not confined(fs_probe(*args), *args)


def test_empty_home_tmpfs_semantics_pass(tmp_path):
    (tmp_path / "h").mkdir()
    args = [f"home:{tmp_path}/h"]
    assert confined(fs_probe(*args), *args)


def test_aborted_or_incomplete_probe_fails():
    observed = ("Traceback (most recent call last):\nPermissionError: [Errno 13] Permission denied: '/home'\n"
                "/mnt/c denied 13\n/run/WSL denied 13\n/root denied 13\n")
    assert not confined(observed, "home:/home", "deny:/mnt/c")
    assert not confined("deny /mnt/c denied\n", "deny:/mnt/c")              # no completion marker
    assert not confined("deny /mnt/c denied\nprobe complete\n", "deny:/mnt/c", "deny:/root")  # argument unanswered
    assert not confined("probe complete\n")                                  # nothing checked


def test_preflight_probes_the_production_worker_confinement():
    pre, run = (OPS / "preflight.sh").read_text(), (OPS / "run-batch.sh").read_text()
    assert '"${WORKER_CONFINE[@]}"' in pre and '"${WORKER_CONFINE[@]}"' in run
    assert "InaccessiblePaths" not in pre and "InaccessiblePaths" not in run   # one definition, in the library
    confine = lib_var("WORKER_CONFINE[*]")
    for prop in ("ProtectSystem=strict", "ProtectHome=yes", "NoNewPrivileges=yes", "InaccessiblePaths=-/mnt",
                 "InaccessiblePaths=-/run/WSL", "InaccessiblePaths=-/root", "RestrictAddressFamilies=AF_INET",
                 "InaccessiblePaths=-/var/lib/vibe-acq/published"):
        assert prop in confine


# ---- K: release ownership ------------------------------------------------------------------------------------------
def make_release(root: Path) -> Path:
    rel = root / "rel"; (rel / "python" / "bin").mkdir(parents=True)
    exe = rel / "python" / "bin" / "python3.12"; exe.write_text("#!/bin/sh\n"); exe.chmod(0o755)
    os.symlink("python3.12", rel / "python" / "bin" / "python")
    (rel / "RELEASE").write_text("x\n"); (rel / "RELEASE").chmod(0o644)
    for d in (rel, rel / "python", rel / "python" / "bin"):
        d.chmod(0o755)
    return rel


userns = pytest.mark.skipif(not userns_available(), reason="unprivileged user namespaces unavailable")


@userns
def test_symlinks_inside_root_owned_release_pass(tmp_path):
    rel = make_release(tmp_path)
    r = bash('release_findings "$1"', str(rel), userns=True)
    assert r.returncode == 0 and r.stdout == "", r.stdout + r.stderr
    old = subprocess.run(["unshare", "-r", "find", str(rel), "(", "!", "-uid", "0", "-o", "-perm", "/022", ")"],
                         capture_output=True, text=True).stdout
    assert old.strip().endswith("/python")   # the old predicate flagged the symlink


@userns
@pytest.mark.parametrize("defect,kind", [
    (lambda r: (r / "RELEASE").chmod(0o664), "unsafe-mode-or-owner"),
    (lambda r: (r / "python").chmod(0o777), "unsafe-mode-or-owner"),
    (lambda r: (r / "python/bin/python3.12").chmod(0o4755), "unsafe-mode-or-owner"),
    (lambda r: os.symlink("/etc/passwd", r / "python/bin/escape"), "symlink-escapes"),
    (lambda r: os.symlink("../../..", r / "python/bin/up"), "symlink-escapes"),
    (lambda r: os.mkfifo(r / "fifo"), "special-file"),
])
def test_release_defects_are_reported(tmp_path, defect, kind):
    rel = make_release(tmp_path); defect(rel)
    assert kind in bash('release_findings "$1"', str(rel), userns=True).stdout


@needs_nonroot
def test_non_root_owner_is_reported(tmp_path):
    assert "unsafe-mode-or-owner" in bash('release_findings "$1"', str(make_release(tmp_path))).stdout


@needs_nonroot
def test_ancestor_findings(tmp_path):
    assert bash('ancestor_findings /usr/lib').stdout == ""
    assert "ancestor-unsafe" in bash('ancestor_findings "$1"', str(tmp_path)).stdout   # user-owned, /tmp 1777


# ---- L: release integrity and bytecode ----------------------------------------------------------------------------
def digest(rel: Path) -> str:
    out = bash('release_digest "$1"', str(rel)).stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{64}", out)
    return out


def test_digest_detects_post_install_bytecode_and_symlink_changes(tmp_path):
    rel = make_release(tmp_path); base = digest(rel)
    (rel / ".complete").write_text(""); (rel / "RUNTIME_DIGEST").write_text(base)
    assert digest(rel) == base                                    # install markers are excluded
    cache = rel / "python" / "lib" / "encodings" / "__pycache__"; cache.mkdir(parents=True)
    (cache / "utf_8_sig.cpython-312.pyc").write_bytes(b"\x00")   # the file root wrote at 08:22:00
    assert digest(rel) != base
    (cache / "utf_8_sig.cpython-312.pyc").unlink()
    assert digest(rel) == base
    os.remove(rel / "python" / "bin" / "python"); os.symlink("/usr/bin/python3", rel / "python" / "bin" / "python")
    assert digest(rel) != base
    (rel / "sub").mkdir(); (rel / "sub" / ".complete").write_text("x")  # only the top-level marker is excluded
    assert digest(rel) != base


ROOT_PY = re.compile(r'("\$PY"|python3\.12)\s+-I(?P<rest>[^\n]*)')


def test_root_never_runs_the_release_interpreter_without_B():
    root_scripts = ["preflight.sh", "stage0.sh", "run-batch.sh", "approve-batch.sh", "session.sh", "operator-session.sh"]
    found = 0
    for name in root_scripts:
        for m in ROOT_PY.finditer((OPS / name).read_text()):
            line = m.group(0)
            if "pip install" in line:      # stage0 builds the tree before its digest is recorded
                continue
            if name == "operator-session.sh" and not line.startswith("python3.12"):
                continue                   # there "$PY" is the developer's unprivileged research venv
            found += 1
            assert re.match(r"\s*-B\b", m.group("rest")), f"{name}: {line}"
    assert found >= 8


def test_install_records_and_consumers_verify_the_digest():
    stage0, pre, run = ((OPS / n).read_text() for n in ("stage0.sh", "preflight.sh", "run-batch.sh"))
    assert stage0.index('release_digest "$T" > "$T/RUNTIME_DIGEST"') < stage0.index('touch "$REL/.complete"')
    assert "check L_release_integrity" in pre and "check L2_release_unchanged_by_preflight" in pre
    gate = pre.index("Release unverified: not executing it")
    assert pre.index("check L_release_integrity") < gate < pre.index('"$PY"')   # nothing runs $PY before the gate
    receipt = pre[pre.index("finish(){"):pre.index("check(){")]
    assert "/usr/bin/python3 -I -B -" in receipt and '"$PY"' not in receipt   # failed release never executed
    for name in ("approve-batch.sh", "session.sh"):
        text = (OPS / name).read_text()
        assert text.index("RUNTIME_DIGEST") < text.index('"$PY"')
    assert 'receipt.get("runtime_digest") != sys.argv[2]' in run


# ---- recheck findings: the verifier library is itself verified before root sources it --------------------------------
LIB_TRUSTED = re.search(r"^lib_trusted\(\)\{.*?done; \}$", (OPS / "preflight.sh").read_text(), re.M | re.S).group(0)


def lib_trusted(path) -> bool:
    return subprocess.run(["bash", "-c", LIB_TRUSTED + '\nlib_trusted "$1"', "bash", str(path)]).returncode == 0


@needs_nonroot
def test_lib_trusted_requires_root_protected_file_and_ancestors(tmp_path):
    assert lib_trusted("/etc/passwd")
    f = tmp_path / "lib.sh"; f.write_text("")
    assert not lib_trusted(f)                         # developer-owned
    assert not lib_trusted("/tmp")                    # not a file
    os.symlink("/usr/bin/env", tmp_path / "link")
    assert not lib_trusted(tmp_path / "link")


def test_every_root_script_checks_the_library_before_sourcing_it():
    for name in ("preflight.sh", "approve-batch.sh", "run-batch.sh", "session.sh", "stage0.sh"):
        text = (OPS / name).read_text()
        assert text.count("lib_trusted(){") == 1 and LIB_TRUSTED in text, name
        sources = [m.start() for m in re.finditer(r'^\s*\. "\$(REL|LIB)', text, re.M)]
        assert sources and all(text.rindex("lib_trusted \"$", 0, s) < s for s in sources), name


def test_preflight_invalidates_old_receipt_and_clears_stale_probe_paths():
    pre = (OPS / "preflight.sh").read_text()
    assert pre.index('rm -f "$RCPT/latest.json"') < pre.index('lib_trusted "$LIB"') < pre.index('. "$LIB"')
    assert 'rm -rf -- "${a#*:}"' in pre
