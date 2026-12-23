#!/usr/bin/env python3
"""Harbor-style separate trusted verifier (Wave 2 / Step 3).

Security & anti-fake-green invariants:
1. Fail-first verdict: writes verdict.json = FAIL before executing anything,
   so a crash/timeout/kill can never leave a stale PASS behind.
2. Symlink refusal: rejects symlinked verdict paths, scan targets and test
   targets.
3. Trusted structured test results: tests are executed by a runner owned by
   this verifier (source in trusted_test_runner.py, independent of the test tree).
   The runner reports discovered/run/failure/error/skip counts as JSON over
   an inherited pipe fd, HMAC-signed with a per-run nonce the verifier feeds
   it on stdin before the test module is imported. The verifier discards
   standard output and error without parsing them for counts, so a test file printing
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
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import structural_gate  # noqa: E402

from trusted_test_runner import _run_one_test_file  # noqa: E402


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
