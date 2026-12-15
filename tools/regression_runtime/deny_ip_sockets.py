"""Run qualification without a startup hook changing signed runtime identity."""

import ctypes
import errno
import socket
import sys


class Comparison(ctypes.Structure):
    _fields_ = [
        ("argument", ctypes.c_uint),
        ("operator", ctypes.c_int),
        ("value", ctypes.c_uint64),
        ("unused_mask", ctypes.c_uint64),
    ]


def deny_non_unix_sockets():
    seccomp = ctypes.CDLL("libseccomp.so.2")
    seccomp.seccomp_init.argtypes = [ctypes.c_uint32]
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_release.argtypes = [ctypes.c_void_p]
    seccomp.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    seccomp.seccomp_rule_add_array.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(Comparison),
    ]
    seccomp.seccomp_load.argtypes = [ctypes.c_void_p]
    allow = 0x7FFF0000
    deny = 0x00050000 | errno.EPERM
    not_equal = 1
    context = seccomp.seccomp_init(allow)
    if not context:
        raise RuntimeError("Could not create qualification seccomp context")
    try:
        family = Comparison(0, not_equal, socket.AF_UNIX, 0)
        for syscall, compare in (
            (b"socket", family), (b"socketpair", family), (b"io_uring_setup", None),
        ):
            number = seccomp.seccomp_syscall_resolve_name(syscall)
            if number < 0 or seccomp.seccomp_rule_add_array(
                context, deny, number, int(compare is not None),
                ctypes.byref(compare) if compare is not None else None,
            ):
                raise RuntimeError(f"Could not add qualification seccomp rule for {syscall!r}")
        if seccomp.seccomp_load(context):
            raise RuntimeError("Could not enable qualification seccomp rules")
    finally:
        seccomp.seccomp_release(context)


if __name__ == "__main__":
    deny_non_unix_sockets()
    # Verify the kernel enforced both rules before collecting tests.
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            with socket.socket(family):
                raise RuntimeError(f"Qualification seccomp permitted socket family {family}")
        except PermissionError:
            pass
    import pytest

    raise SystemExit(pytest.main(sys.argv[1:]))
