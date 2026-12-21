#!/usr/bin/env python3
"""Harbor-style separate trusted verifier (Wave 2 / Step 3).

Security & anti-fake-green invariants:
1. Fail-first verdict: writes verdict.json = FAIL before executing anything,
   so a crash/timeout/kill can never leave a stale PASS behind.
2. Symlink refusal: rejects symlinked verdict paths, scan targets and test
   targets.
3. Trusted structured test results: tests are executed by a runner owned by
   this verifier (source embedded below, never taken from the test tree).
   The runner reports discovered/run/failure/error/skip counts as JSON over
   an inherited pipe fd, HMAC-signed with a per-run nonce the verifier feeds
   it on stdin before the test module is imported. Test stdout/stderr is
   captured separately and never parsed for counts, so a test file printing
   a forged ``Ran 999 tests`` line cannot manufacture a PASS. A missing,
   malformed or badly-signed result is a FAIL.
4. Zero-skip & non-zero-test floor: any skipped test or zero tests actually
   run forces FAIL (zero_tests_ran is reported before unittest_failed).
5. Honest receipt signing: HMAC-SHA256 when a key is configured, else an
   explicit ``unsigned_dev_only`` marker. Production mode refuses to issue
   a PASS without a signing key and without a repo-root path constraint,
   and ``receipt_acceptable(..., production=True)`` rejects unsigned
   receipts. Unsigned PASS is a dev-only convenience, never production proof.
6. Atomic verdict writes: complete write loop to a private temp file in the
   verdict directory, fsync, then os.replace onto the verdict path, then
   fsync of the directory. Readers never see a truncated verdict.

Trust boundary (read before relying on this):
``python3 -I`` is interpreter isolation only: it ignores PYTHON* env vars,
the user site directory and the script directory on sys.path. It is NOT a
sandbox. Test code runs as the same OS user as the verifier and can read and
write files, read the environment, and use the network. This verifier
protects against accidental fake-green (zero tests, skipped tests, silent
stubs, forged runner output lines, missing scan targets) and against stale
or unsigned receipts. It does not make untrusted/malicious test code safe:
code that actively attacks the verifier process itself is out of scope.
Only run test code you already trust to execute. Path checks (symlink,
repo-root) are likewise not race-proof against a concurrent attacker who
already has write access to the tree.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import structural_gate  # noqa: E402

# Runner executed in the child interpreter. It is part of this verifier, not
# of the code under test. Protocol:
#   argv: [runner, <test_file>, <result_fd>]
#   stdin: one line, hex nonce (read and consumed before importing tests)
#   result_fd: one JSON line {"payload": {...}, "signature": hex hmac}
# Test stdout/stderr is redirected to buffers during import+run so printed
# text can never be mistaken for runner output.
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
real_stdout, real_stderr = sys.stdout, sys.stderr
sys.stdout = io.StringIO()
sys.stderr = io.StringIO()
try:
    parent = os.path.dirname(os.path.abspath(test_path))
    if parent not in sys.path:
        sys.path.insert(0, parent)
    spec = importlib.util.spec_from_file_location("_trusted_test_module", test_path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load test module: " + test_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    suite = Loader().loadTestsFromModule(module)
    payload["discovered_count"] = suite.countTestCases()
    stream = io.StringIO()
    result = Runner(stream=stream, verbosity=2).run(suite)
    payload["tests_run"] = int(result.testsRun)
    payload["failures"] = len(result.failures)
    payload["errors"] = len(result.errors)
    payload["skipped"] = len(result.skipped)
    payload["expected_failures"] = len(result.expectedFailures)
    payload["unexpected_successes"] = len(result.unexpectedSuccesses)
    payload["was_successful"] = bool(result.wasSuccessful())
except BaseException as exc:  # runner must always report, never die silently
    payload["runner_error"] = type(exc).__name__ + ": " + str(exc)
finally:
    sys.stdout = real_stdout
    sys.stderr = real_stderr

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


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sign_payload(payload: dict[str, Any], hmac_key: str | None) -> dict[str, Any]:
    out = dict(payload)
    out.pop("signature", None)
    out.pop("signature_mode", None)
    canonical = json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if hmac_key:
        sig = hmac.new(hmac_key.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
        out["signature_mode"] = "hmac-sha256"
        out["signature"] = sig
    else:
        out["signature_mode"] = "unsigned_dev_only"
        out["signature"] = None
    return out


def verify_receipt_signature(receipt: dict[str, Any], hmac_key: str) -> bool:
    if receipt.get("signature_mode") != "hmac-sha256" or not isinstance(receipt.get("signature"), str):
        return False
    expected = _sign_payload(receipt, hmac_key)["signature"]
    return hmac.compare_digest(receipt["signature"], expected)


def receipt_acceptable(receipt: dict[str, Any], *, hmac_key: str | None = None,
                       production: bool = False) -> bool:
    """Consumer-side gate. Production accepts only a PASS receipt with a
    valid HMAC signature; unsigned_dev_only is always rejected there."""
    if receipt.get("status") != "PASS":
        return False
    if production:
        return bool(hmac_key) and verify_receipt_signature(receipt, hmac_key or "")
    if hmac_key:
        return verify_receipt_signature(receipt, hmac_key)
    return receipt.get("signature_mode") == "unsigned_dev_only"


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write to verdict temp file")
        view = view[written:]


def _write_verdict_nofollow(path: Path, payload: dict[str, Any], hmac_key: str | None) -> dict[str, Any]:
    """Write verdict JSON atomically while refusing symlinks on parent/target.

    Complete-write loop into a private O_EXCL temp file in the same
    directory, fsync, os.replace onto the target (rename replaces a symlink
    itself rather than following it), then fsync the directory.
    """
    if path.is_symlink():
        raise PermissionError(f"Refusing symlink verdict path: {path}")
    for parent in path.parents:
        if parent.is_symlink():
            raise PermissionError(f"Refusing symlink parent in verdict path: {parent}")
    path.parent.mkdir(parents=True, exist_ok=True)
    signed = _sign_payload(payload, hmac_key)
    data = (json.dumps(signed, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    tmp_path: Path | None = None
    fd: int | None = None
    for _ in range(16):
        candidate = path.parent / f".{path.name}.tmp-{secrets.token_hex(8)}"
        try:
            fd = os.open(str(candidate), flags, 0o600)
            tmp_path = candidate
            break
        except FileExistsError:  # noqa: AFG001 - name collision, retry with a fresh random name
            continue
    if fd is None or tmp_path is None:
        raise OSError(f"Cannot create verdict temp file in {path.parent}")
    try:
        try:
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp_path, path)
        tmp_path = None
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return signed


def _path_violation(target: str | Path, repo_root: Path | None) -> str | None:
    """Return a fail reason if target escapes repo_root or is symlinked."""
    p = Path(target)
    if p.is_symlink():
        return "symlink_target_rejected"
    if repo_root is None:
        return None
    root = repo_root.resolve()
    # Any symlinked component between root and target is refused.
    try:
        rel = p.absolute().relative_to(root)
    except ValueError:
        rel = None
    if rel is not None:
        cursor = root
        for part in rel.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                return "symlink_target_rejected"
    resolved = p.resolve()
    if resolved != root and root not in resolved.parents:
        return "path_outside_repo_root"
    return None


def _run_one_test_file(tf_path: Path, timeout_s: float) -> dict[str, Any]:
    """Run one test file via the trusted runner; return structured result.

    Never parses test stdout/stderr for counts.
    """
    nonce = secrets.token_bytes(32)
    read_fd, write_fd = os.pipe()
    chunks: list[bytes] = []

    def _drain() -> None:
        while True:
            try:
                chunk = os.read(read_fd, 65536)
            except OSError:
                return
            if not chunk:
                return
            chunks.append(chunk)

    reader = threading.Thread(target=_drain, daemon=True)
    reader.start()
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-c", _TRUSTED_RUNNER_SRC, str(tf_path), str(write_fd)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            pass_fds=(write_fd,),
        )
    except OSError as exc:
        os.close(write_fd)
        reader.join(timeout=2)
        os.close(read_fd)
        return {"ok": False, "reason": "trusted_runner_spawn_failed", "error": str(exc),
                "ran_count": 0, "returncode": None}
    os.close(write_fd)
    try:
        _stdout, _stderr = proc.communicate(input=nonce.hex() + "\n", timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:  # noqa: AFG001 - already killed; timeout verdict below stands
            proc.kill()
        reader.join(timeout=2)
        os.close(read_fd)
        return {"ok": False, "reason": "timeout", "ran_count": 0, "returncode": None}
    reader.join(timeout=5)
    os.close(read_fd)

    raw = b"".join(chunks).strip()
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


def run_trusted_verification(
    *,
    verdict_path: str | Path,
    scan_targets: list[str | Path],
    test_files: list[str | Path],
    timeout_s: float = 60.0,
    hmac_key: str | None = None,
    repo_root: str | Path | None = None,
    production: bool = False,
    require_signature: bool = False,
) -> dict[str, Any]:
    vpath = Path(verdict_path)
    t0 = time.monotonic()
    root = Path(repo_root) if repo_root is not None else None

    def fail(reason: str, **extra: Any) -> dict[str, Any]:
        return _write_verdict_nofollow(
            vpath,
            {
                "schema": "trusted-verifier/v1",
                "status": "FAIL",
                "reason": reason,
                "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
                "verified_at_utc": _utc_now(),
                **extra,
            },
            hmac_key,
        )

    # Step 1: Fail-first verdict persisted BEFORE any execution or checks
    # that could be bypassed by a crash. (Symlinked verdict path raises.)
    _write_verdict_nofollow(
        vpath,
        {
            "schema": "trusted-verifier/v1",
            "status": "FAIL",
            "reason": "verifier_started_incomplete",
            "verified_at_utc": _utc_now(),
        },
        hmac_key,
    )

    # Production gates: no unsigned PASS, no unconstrained paths.
    if (production or require_signature) and not hmac_key:
        return fail("unsigned_receipt_forbidden_in_production")
    if production and root is None:
        return fail("repo_root_required_in_production")
    if root is not None and not root.is_dir():
        return fail("repo_root_missing", target=str(root))

    # Path constraints for scan and test targets.
    for target in list(scan_targets) + list(test_files):
        violation = _path_violation(target, root)
        if violation is not None:
            kind = "symlink_test_target_rejected" if (
                violation == "symlink_target_rejected" and target in test_files) else violation
            return fail(kind, target=str(target))

    # Step 2: Millisecond anti-fake-green structural gate (fail-closed on
    # missing/empty scan targets inside structural_gate.scan_paths).
    gate_res = structural_gate.scan_paths(scan_targets)
    if not gate_res["ok"]:
        return fail("structural_gate_failed", structural_gate=gate_res)

    # Step 3: Execute each test file via the trusted structured runner.
    # Note: python3 -I is interpreter isolation, not a sandbox (see module
    # docstring trust boundary).
    if not test_files:
        return fail("no_test_files_provided", structural_gate=gate_res)

    test_results: list[dict[str, Any]] = []
    overall_ok = True
    fail_reason = ""
    for tf in test_files:
        tf_path = Path(tf)
        if not tf_path.is_file():
            test_results.append({"file": str(tf), "ok": False,
                                 "reason": "test_file_missing", "ran_count": 0})
            overall_ok = False
            fail_reason = "test_file_missing"
            break
        result = _run_one_test_file(tf_path.resolve(), timeout_s)
        reason = result["reason"]
        if reason == "timeout":
            fail_reason = "test_timeout"
        elif not result["ok"]:
            fail_reason = reason
        test_results.append({"file": str(tf), **result})
        if not result["ok"]:
            overall_ok = False
            break

    return _write_verdict_nofollow(
        vpath,
        {
            "schema": "trusted-verifier/v1",
            "status": "PASS" if overall_ok else "FAIL",
            "reason": "all_gates_passed" if overall_ok else fail_reason,
            "structural_gate": gate_res,
            "test_results": test_results,
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
            "verified_at_utc": _utc_now(),
        },
        hmac_key,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Harbor-style separate trusted verifier "
                    "(python3 -I is interpreter isolation, not a sandbox; "
                    "only run test code trusted to execute as this user)")
    ap.add_argument("--verdict", required=True, help="Output path for verdict JSON (non-symlink)")
    ap.add_argument("--scan", nargs="+", required=True, help="Paths for structural gate")
    ap.add_argument("--tests", nargs="+", required=True,
                    help="Unittest .py files to execute via the trusted structured runner")
    ap.add_argument("--timeout", type=float, default=60.0, help="Per-test-file timeout seconds")
    ap.add_argument("--repo-root", default=None,
                    help="Constrain scan/test paths to this repository root")
    ap.add_argument("--production", action="store_true",
                    help="Production mode: require VERIFIER_HMAC_KEY and --repo-root; "
                         "unsigned receipts are refused")
    ap.add_argument("--require-signature", action="store_true",
                    help="Refuse to issue PASS without VERIFIER_HMAC_KEY")
    args = ap.parse_args(argv)

    hmac_key = os.environ.get("VERIFIER_HMAC_KEY") or None
    production = args.production or os.environ.get("VERIFIER_PRODUCTION") == "1"
    require_signature = args.require_signature or os.environ.get("VERIFIER_REQUIRE_SIGNATURE") == "1"
    verdict = run_trusted_verification(
        verdict_path=args.verdict,
        scan_targets=args.scan,
        test_files=args.tests,
        timeout_s=args.timeout,
        hmac_key=hmac_key,
        repo_root=args.repo_root,
        production=production,
        require_signature=require_signature,
    )
    print(json.dumps(verdict, ensure_ascii=False, indent=2))
    return 0 if verdict["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
