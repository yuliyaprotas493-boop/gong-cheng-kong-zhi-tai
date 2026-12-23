#!/usr/bin/env python3
"""Adversarial anti-fake-green tests for structural_gate.py and trusted_verifier.py."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import structural_gate  # noqa: E402
import trusted_verifier  # noqa: E402
from trusted_scanner_cases import StructuralScannerCases  # noqa: E402


class TestTrustedVerifier(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_catches_silent_except_and_env_bypass_and_stub(self) -> None:
        bad = self.root / "prod.py"
        bad.write_text(
            "import os\n"
            "ALLOW = os.getenv('ALLOW_UNSAFE', 'true')\n"
            "def f():\n"
            "    try:\n"
            "        1 / 0\n"
            "    except Exception:\n"
            "        pass\n"
            "def g():\n"
            "    raise NotImplementedError('later')\n",
            encoding="utf-8",
        )
        res = structural_gate.scan_paths([bad])
        self.assertFalse(res["ok"])
        rules = {f["rule"] for f in res["findings"]}
        self.assertEqual(rules, {"AFG001", "AFG003", "AFG004"})

    def test_skipped_test_forced_fail(self) -> None:
        t = self.root / "test_skip.py"
        t.write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    @unittest.skip('later')\n"
            "    def test_a(self):\n"
            "        self.assertTrue(True)\n",
            encoding="utf-8",
        )
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json",
            scan_targets=[t],
            test_files=[t],
        )
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "structural_gate_failed")

        # Even if scan target doesn't include test file, runtime skip detector still forces FAIL
        clean_prod = self.root / "clean.py"
        clean_prod.write_text("def ok():\n    return 1\n", encoding="utf-8")
        v2 = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v2.json",
            scan_targets=[clean_prod],
            test_files=[t],
        )
        self.assertEqual(v2["status"], "FAIL")
        self.assertEqual(v2["reason"], "skipped_tests_forbidden")

    def test_zero_tests_ran_forced_fail(self) -> None:
        empty_t = self.root / "test_empty.py"
        empty_t.write_text("import unittest\nclass T(unittest.TestCase):\n    pass\n", encoding="utf-8")
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json",
            scan_targets=[empty_t],
            test_files=[empty_t],
        )
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "zero_tests_ran")

    def test_symlink_verdict_and_symlink_test_rejected(self) -> None:
        real_t = self.root / "test_real.py"
        real_t.write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n", encoding="utf-8")
        link_t = self.root / "test_link.py"
        os.symlink(real_t, link_t)

        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json",
            scan_targets=[real_t],
            test_files=[link_t],
        )
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "symlink_test_target_rejected")

        target_file = self.root / "outside.json"
        link_v = self.root / "verdict_link.json"
        os.symlink(target_file, link_v)
        with self.assertRaises(PermissionError):
            trusted_verifier.run_trusted_verification(
                verdict_path=link_v,
                scan_targets=[real_t],
                test_files=[real_t],
            )

    def test_timeout_leaves_fail_verdict(self) -> None:
        slow_t = self.root / "test_slow.py"
        slow_t.write_text(
            "import time, unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_hang(self):\n"
            "        time.sleep(5)\n",
            encoding="utf-8",
        )
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json",
            scan_targets=[slow_t],
            test_files=[slow_t],
            timeout_s=0.3,
        )
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "test_timeout")

    def test_clean_pass_with_hmac_and_honest_unsigned_mode(self) -> None:
        good_t = self.root / "test_good.py"
        good_t.write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_math(self):\n"
            "        self.assertEqual(2 + 2, 4)\n",
            encoding="utf-8",
        )
        v_signed = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v_signed.json",
            scan_targets=[good_t],
            test_files=[good_t],
            hmac_key="secret-test-key",
        )
        self.assertEqual(v_signed["status"], "PASS")
        self.assertEqual(v_signed["signature_mode"], "hmac-sha256")
        self.assertTrue(trusted_verifier.verify_receipt_signature(v_signed, "secret-test-key"))
        self.assertFalse(trusted_verifier.verify_receipt_signature(v_signed, "wrong-key"))

        v_unsigned = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v_unsigned.json",
            scan_targets=[good_t],
            test_files=[good_t],
            hmac_key=None,
        )
        self.assertEqual(v_unsigned["status"], "PASS")
        self.assertEqual(v_unsigned["signature_mode"], "unsigned_dev_only")
        self.assertIsNone(v_unsigned["signature"])


class TestReworkRegressions(StructuralScannerCases, unittest.TestCase):
    """Regression tests for the GPT-6.3 re-review rejection (封驳) items."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write(self, name: str, text: str) -> Path:
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    # --- 1. Test count cannot be forged by printed runner text ---
    def test_forged_ran_text_with_zero_tests_fails(self) -> None:
        t = self._write(
            "test_forge.py",
            "import sys, unittest\n"
            "print('Ran 999 tests in 0.001s')\n"
            "print('Ran 999 tests in 0.001s', file=sys.stderr)\n"
            "print('OK')\n"
            "class T(unittest.TestCase):\n"
            "    pass\n",
        )
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[t], test_files=[t])
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "zero_tests_ran")
        self.assertEqual(v["test_results"][0]["ran_count"], 0)

    def test_forged_ran_text_does_not_inflate_real_count_or_hide_failure(self) -> None:
        t = self._write(
            "test_forge_fail.py",
            "import unittest\n"
            "print('Ran 999 tests in 0.001s')\n"
            "class T(unittest.TestCase):\n"
            "    def test_bad(self):\n"
            "        self.assertEqual(1, 2)\n",
        )
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[t], test_files=[t])
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "unittest_failed")
        self.assertEqual(v["test_results"][0]["ran_count"], 1)

    def test_printed_output_does_not_accumulate_in_the_runner(self) -> None:
        script = self._write("test_noisy.py", """
import sys, tracemalloc, unittest
class Noisy(unittest.TestCase):
    def test_loud(self):
        tracemalloc.start()
        chunk = "x" * 16384
        for _ in range(512):
            print(chunk)
            print(chunk, file=sys.stderr)
        peak = tracemalloc.get_traced_memory()[1]
        self.assertLess(peak, 2 << 20)
""")
        report = trusted_verifier._run_one_test_file(script, 10)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["ran_count"], 1)

    def test_same_size_and_time_do_not_reuse_a_passing_test(self) -> None:
        import py_compile
        test = self._write("test_version.py", """
import unittest
class Version(unittest.TestCase):
    def test_value(self):
        self.assertEqual(1, 1)
""")
        before = test.stat()
        py_compile.compile(str(test), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        test.write_text(test.read_text().replace("1, 1", "1, 2"))
        os.utime(test, ns=(before.st_atime_ns, before.st_mtime_ns))
        result = trusted_verifier._run_one_test_file(test, 10)
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["reason"], "unittest_failed")

    def test_background_process_prevents_pass_and_dies_on_timeout(self) -> None:
        import subprocess
        # Reap grandchildren only inside a dedicated test process.
        helper = """
import os, signal, sys
from pathlib import Path
from trusted_test_runner import _run_one_test_file
from offline_processes import adopt_orphans
if sys.platform == 'linux':
    adopt_orphans()
result = _run_one_test_file(Path(sys.argv[1]), float(sys.argv[2]))
assert not result['ok'] and result['reason'] == sys.argv[3], result
if sys.platform == 'linux':
    _, status = os.waitpid(-1, 0)
    assert os.waitstatus_to_exitcode(status) == -signal.SIGKILL, status
"""
        for delay, reason in [(0, "test_left_background_process"), (5, "timeout")]:
            test = self._write("test_job.py", f"""
import subprocess, sys, time, unittest
class Job(unittest.TestCase):
    def test_job(self):
        job = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(4)"])
        time.sleep({delay})
""")
            subprocess.run([sys.executable, "-B", "-c", helper, str(test), "1.5", reason],
                           cwd=HERE, check=True, timeout=10)

    def test_import_crash_is_fail_not_pass(self) -> None:
        t = self._write("test_crash.py", "raise RuntimeError('boom at import')\n")
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[t], test_files=[t])
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "zero_tests_ran")

    # --- 2. Empty / missing scan targets fail closed ---
    def test_missing_and_empty_scan_targets_fail_closed(self) -> None:
        missing = self.root / "does_not_exist.py"
        res = structural_gate.scan_paths([missing])
        self.assertFalse(res["ok"])
        self.assertEqual(res["files_scanned"], 0)
        self.assertIn("AFG005", {f["rule"] for f in res["findings"]})

        empty_dir = self.root / "empty"
        empty_dir.mkdir()
        self.assertFalse(structural_gate.scan_paths([empty_dir])["ok"])

        self.assertFalse(structural_gate.scan_paths([])["ok"])

        not_py = self._write("notes.txt", "hello\n")
        self.assertFalse(structural_gate.scan_paths([not_py])["ok"])

        with self.assertRaises(ValueError):
            structural_gate.collect_py_files([missing])

        # Through the verifier: typo'd scan path cannot PASS.
        good = self._write(
            "test_good2.py",
            "import unittest\nclass T(unittest.TestCase):\n"
            "    def test_ok(self):\n        self.assertTrue(True)\n")
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[missing], test_files=[good])
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "structural_gate_failed")

    # --- Production items: unsigned refusal, atomic write, repo root ---
    def _good_test(self, name: str = "test_prod_good.py") -> Path:
        return self._write(
            name,
            "import unittest\nclass T(unittest.TestCase):\n"
            "    def test_ok(self):\n        self.assertEqual(2 + 2, 4)\n")

    def test_production_refuses_unsigned_and_unconstrained(self) -> None:
        good = self._good_test()
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[good],
            test_files=[good], production=True, repo_root=self.root)
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "unsigned_receipt_forbidden_in_production")

        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[good],
            test_files=[good], production=True, hmac_key="k")
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "repo_root_required_in_production")

        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[good],
            test_files=[good], production=True, hmac_key="k",
            repo_root=self.root)
        self.assertEqual(v["status"], "PASS")
        self.assertTrue(trusted_verifier.receipt_acceptable(
            v, hmac_key="k", production=True))
        self.assertFalse(trusted_verifier.receipt_acceptable(
            {**v, "signature_mode": "unsigned_dev_only", "signature": None},
            hmac_key="k", production=True))

    def test_cli_production_without_key_exits_nonzero(self) -> None:
        good = self._good_test()
        with mock.patch.dict(os.environ, {}, clear=True):
            rc = trusted_verifier.main([
                "--verdict", str(self.root / "v.json"),
                "--scan", str(good), "--tests", str(good),
                "--production", "--repo-root", str(self.root)])
        self.assertEqual(rc, 1)
        verdict = json.loads((self.root / "v.json").read_text(encoding="utf-8"))
        self.assertEqual(verdict["status"], "FAIL")

    def test_repo_root_constraint_rejects_outside_paths(self) -> None:
        inside = self._good_test("repo/test_inside.py")
        outside = self._good_test("elsewhere/test_outside.py")
        repo = self.root / "repo"
        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[inside],
            test_files=[outside], repo_root=repo, hmac_key="k")
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "path_outside_repo_root")

        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[outside],
            test_files=[inside], repo_root=repo, hmac_key="k")
        self.assertEqual(v["status"], "FAIL")
        self.assertEqual(v["reason"], "path_outside_repo_root")

        v = trusted_verifier.run_trusted_verification(
            verdict_path=self.root / "v.json", scan_targets=[inside],
            test_files=[inside], repo_root=repo, hmac_key="k")
        self.assertEqual(v["status"], "PASS")

    def test_verdict_write_complete_under_partial_writes_and_no_temp_left(self) -> None:
        good = self._good_test()
        verdict_path = self.root / "v.json"
        verdict_path.write_text('{"stale": "PASS"}\n', encoding="utf-8")
        real_write = os.write

        def one_byte_at_a_time(fd, data):
            return real_write(fd, bytes(data[:1]))

        with mock.patch.object(trusted_verifier.os, "write", one_byte_at_a_time):
            v = trusted_verifier.run_trusted_verification(
                verdict_path=verdict_path, scan_targets=[good],
                test_files=[good], hmac_key="k")
        self.assertEqual(v["status"], "PASS")
        on_disk = json.loads(verdict_path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["status"], "PASS")
        self.assertTrue(trusted_verifier.verify_receipt_signature(on_disk, "k"))
        leftovers = [p.name for p in self.root.iterdir() if ".tmp-" in p.name]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
