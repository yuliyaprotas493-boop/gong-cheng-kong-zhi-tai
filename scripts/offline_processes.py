"""Recover orphaned test children when PID 1 in a Linux container is not an init.

Use only in single-purpose, serial test supervisors. Run after waiting on
the direct Popen child, never inside a product worker or a shared test runner.
"""
import ctypes
import os
import sys
import time

_PR_SET_CHILD_SUBREAPER = 36


def adopt_orphans():
    if sys.platform != "linux":
        raise RuntimeError("Linux child supervision required")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def collect_orphans(timeout=8.0):
    """Wait only for descendants reparented to this dedicated test process."""
    deadline = time.monotonic() + timeout
    count = 0
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return count
        if pid:
            count += 1
        elif time.monotonic() < deadline:
            time.sleep(0.01)
        else:
            raise TimeoutError("offline command left a live descendant")
