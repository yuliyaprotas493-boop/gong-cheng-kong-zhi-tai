"""Isolated unittest process and structured result transport for the verifier.

The trusted verifier accepts only the authenticated result on its private
pipe. Ordinary output is discarded at the process boundary. This is suitable
for trusted tests and provides no OS sandbox.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import selectors
import signal
import subprocess
import sys
import time
from typing import Any

_RESULT_LIMIT = 65536

# Runner executed in the child interpreter. It is part of this verifier, not
# of the code under test. Protocol:
#   argv: [runner, <test_file>, <result_fd>]
#   stdin: one line, hex nonce (read and consumed before importing tests)
#   result_fd: one JSON line {"payload": {...}, "signature": hex hmac}
# Test output never enters the result pipe or accumulates in memory.
_TRUSTED_RUNNER_SRC = r"""
import hashlib
import hmac
import importlib.util
import io
import json
import os
import sys
import unittest

nonce_hex = sys.stdin.readline().strip()
sys.stdin = io.StringIO("")
test_path = sys.argv[1]
result_fd = int(sys.argv[2])
sys.argv = [test_path]

# Capture trusted references before importing any test code.
Loader = unittest.TestLoader
Runner = unittest.TextTestRunner

payload = {
    "discovered_count": 0,
    "tests_run": 0,
    "failures": 0,
    "errors": 0,
    "skipped": 0,
    "expected_failures": 0,
    "unexpected_successes": 0,
    "was_successful": False,
    "runner_error": None,
}
os.set_inheritable(result_fd, False)
try:
    parent = os.path.dirname(os.path.abspath(test_path))
    if parent not in sys.path:
        sys.path.insert(0, parent)
    spec = importlib.util.spec_from_file_location("_trusted_test_module", test_path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load test module: " + test_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    # The test file is the evidence. A timestamp-based .pyc can still
    # describe an earlier, same-sized version written within one second.
    with open(test_path, "rb") as source:
        code = compile(source.read(), test_path, "exec", dont_inherit=True)
    exec(code, module.__dict__)
    suite = Loader().loadTestsFromModule(module)
    payload["discovered_count"] = suite.countTestCases()
    result = Runner(stream=sys.stderr, verbosity=2).run(suite)
    payload["tests_run"] = int(result.testsRun)
    payload["failures"] = len(result.failures)
    payload["errors"] = len(result.errors)
    payload["skipped"] = len(result.skipped)
    payload["expected_failures"] = len(result.expectedFailures)
    payload["unexpected_successes"] = len(result.unexpectedSuccesses)
    payload["was_successful"] = bool(result.wasSuccessful())
except BaseException as exc:  # runner must always report, never die silently
    payload["runner_error"] = (type(exc).__name__ + ": " + str(exc))[:4096]

canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
try:
    key = bytes.fromhex(nonce_hex)
except ValueError:
    key = b""
signature = hmac.new(key, canonical, hashlib.sha256).hexdigest()
data = (json.dumps({"payload": payload, "signature": signature}) + "\n").encode("utf-8")
view = memoryview(data)
while view:
    written = os.write(result_fd, view)
    view = view[written:]
os.close(result_fd)
sys.exit(0 if payload["was_successful"] and payload["tests_run"] > 0 else 1)
"""


def _collect(proc: subprocess.Popen, nonce: bytes, fd: int, timeout: float) -> bytes:
    """Drain the private pipe and wait for exit within one time budget."""
    deadline = time.monotonic() + timeout
    with proc.stdin as stream:
        stream.write((nonce.hex() + "\n").encode("ascii"))
    result = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise subprocess.TimeoutExpired(proc.args, timeout)
            chunk = os.read(fd, _RESULT_LIMIT + 1 - len(result))
            if not chunk:
                break
            result.extend(chunk)
            if len(result) > _RESULT_LIMIT:
                raise ValueError("oversized runner result")
    proc.wait(timeout=max(0.0, deadline - time.monotonic()))
    return bytes(result).strip()


def _stop_group(proc: subprocess.Popen) -> bool:
    """The runner is a new session leader. No other test shares this group."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        return False
    finally:
        proc.wait()
    return True


def _run_one_test_file(tf_path: Path, timeout_s: float) -> dict[str, Any]:
    """Trust only the structured result. Do not leave ordinary child jobs running."""
    nonce = secrets.token_bytes(32)
    read_fd, write_fd = os.pipe()
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-c", _TRUSTED_RUNNER_SRC, str(tf_path), str(write_fd)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=(write_fd,),
            start_new_session=True,
        )
    except OSError as exc:
        os.close(read_fd)
        return {"ok": False, "reason": "trusted_runner_spawn_failed", "error": str(exc),
                "ran_count": 0, "returncode": None}
    finally:
        os.close(write_fd)

    try:
        raw = _collect(proc, nonce, read_fd, timeout_s)
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "timeout", "ran_count": 0, "returncode": None}
    except (OSError, ValueError):
        return {"ok": False, "reason": "trusted_runner_result_invalid",
                "ran_count": 0, "returncode": proc.returncode}
    finally:
        os.close(read_fd)
        leftover = _stop_group(proc)

    if leftover:
        return {"ok": False, "reason": "test_left_background_process",
                "ran_count": 0, "returncode": proc.returncode}
    try:
        envelope = json.loads(raw.decode("utf-8"))
        payload = envelope["payload"]
        signature = envelope["signature"]
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        expected = hmac.new(nonce, canonical, hashlib.sha256).hexdigest()
        if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
            raise ValueError("bad runner signature")
        ran_count = int(payload["tests_run"])
        discovered = int(payload["discovered_count"])
        failures = int(payload["failures"])
        errors = int(payload["errors"])
        skipped = int(payload["skipped"])
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return {"ok": False, "reason": "trusted_runner_result_invalid",
                "ran_count": 0, "returncode": proc.returncode}

    base = {
        "ran_count": ran_count,
        "discovered_count": discovered,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "returncode": proc.returncode,
    }
    # Order matters: zero_tests_ran before unittest_failed (a file that
    # discovers/runs nothing must not be reported as a mere test failure).
    if ran_count <= 0:
        return {**base, "ok": False, "reason": "zero_tests_ran"}
    if payload.get("runner_error") or failures > 0 or errors > 0 or proc.returncode != 0:
        return {**base, "ok": False, "reason": "unittest_failed"}
    if skipped > 0:
        return {**base, "ok": False, "reason": "skipped_tests_forbidden"}
    if discovered != ran_count:
        return {**base, "ok": False, "reason": "test_count_mismatch"}
    if not payload.get("was_successful"):
        return {**base, "ok": False, "reason": "unittest_failed"}
    return {**base, "ok": True, "reason": "ok"}
