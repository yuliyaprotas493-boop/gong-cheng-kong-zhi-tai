#!/usr/bin/env python3
"""Adversarial anti-fake-green tests for structural_gate.py and trusted_verifier.py."""
from __future__ import annotations

import ast
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import structural_gate  # noqa: E402
import trusted_verifier  # noqa: E402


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


class TestReworkRegressions(unittest.TestCase):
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

    def _rules(self, path: Path) -> set:
        res = structural_gate.scan_paths([path])
        return {f["rule"] for f in res["findings"]}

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

    # --- 3. Structural rule coverage ---
    def test_skip_forms_all_flagged(self) -> None:
        cases = {
            "test_a.py": "import pytest\n@pytest.mark.skipif(True, reason='x')\ndef test_a():\n    assert True\n",
            "test_b.py": "import pytest\n@pytest.mark.skip(reason='x')\ndef test_b():\n    assert True\n",
            "test_c.py": "from pytest import mark\n@mark.skipif(True)\ndef test_c():\n    assert True\n",
            "test_d.py": "from unittest import skipIf\n@skipIf(True, 'x')\ndef test_d():\n    assert True\n",
            "test_e.py": "import unittest\nclass T(unittest.TestCase):\n    def test_e(self):\n        raise unittest.SkipTest('x')\n",
            "test_f.py": "from unittest import SkipTest\ndef test_f():\n    raise SkipTest\n",
            "test_g.py": "import unittest\nclass T(unittest.TestCase):\n    def test_g(self):\n        self.skipTest('x')\n",
            "test_h.py": "import pytest\npytestmark = pytest.mark.skip(reason='x')\ndef test_h():\n    assert True\n",
            "test_i.py": "import unittest\nclass T(unittest.TestCase):\n    __unittest_skip__ = True\n    def test_i(self):\n        self.assertTrue(True)\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.assertIn("AFG002", self._rules(self._write(name, text)))

    def test_stub_conditional_nested_and_qualified_flagged(self) -> None:
        p = self._write(
            "prod_stub.py",
            "import builtins\n"
            "def a(flag):\n"
            "    if flag:\n"
            "        raise NotImplementedError('later')\n"
            "    return 1\n"
            "def b():\n"
            "    try:\n"
            "        raise builtins.NotImplementedError\n"
            "    except RuntimeError:\n"
            "        raise\n"
            "def c():\n"
            "    while True:\n"
            "        raise NotImplemented\n",
        )
        res = structural_gate.scan_paths([p])
        afg004 = [f for f in res["findings"] if f["rule"] == "AFG004"]
        self.assertEqual(len(afg004), 3)

    def test_stub_exemptions_abstract_and_test_file(self) -> None:
        p = self._write(
            "prod_abstract.py",
            "import abc\n"
            "class Base(abc.ABC):\n"
            "    @abc.abstractmethod\n"
            "    def go(self):\n"
            "        raise NotImplementedError\n",
        )
        self.assertNotIn("AFG004", self._rules(p))
        t = self._write(
            "test_stub_ok.py",
            "def helper():\n    raise NotImplementedError\n")
        self.assertNotIn("AFG004", self._rules(t))

    def test_env_flag_forms_flagged_and_safe_defaults_clean(self) -> None:
        bad = self._write(
            "prod_env.py",
            "import os\n"
            "from os import getenv\n"
            "A = os.environ.get('ALLOW_UNSAFE', 'on')\n"
            "B = getenv('MY_SKIP_VERIFY_MODE', default='yes')\n"
            "os.environ.setdefault('DISABLE_AUTH', '1')\n"
            "os.environ['BYPASS_GATE'] = 'true'\n"
            "C = os.getenv('FORCE_PASS') or 'true'\n"
            "D = os.environ.get('SKIP_GATE') or True\n",
        )
        res = structural_gate.scan_paths([bad])
        self.assertEqual(
            len([f for f in res["findings"] if f["rule"] == "AFG003"]), 6)

        safe = self._write(
            "prod_env_safe.py",
            "import os\n"
            "A = os.getenv('ALLOW_UNSAFE', 'false')\n"
            "B = os.getenv('FEATURE_X', 'true')\n"
            "C = os.environ.get('DISABLE_AUTH')\n",
        )
        self.assertEqual(structural_gate.scan_paths([safe])["findings"], [])

    def test_env_flag_all_forms_flagged(self) -> None:
        # Every AFG003 form the Python scanner flags; the YAML pack must
        # carry a pattern for each (checked in the YAML mirror test below).
        callees = ("os.getenv", "getenv", "os.environ.get", "environ.get")
        forms = []
        for c in callees:
            forms += [
                f"A = {c}('SKIP_VERIFY', '1')",
                f"A = {c}('SKIP_VERIFY', default='yes')",
                f"A = {c}('SKIP_VERIFY') or '1'",
                f"A = {c}('SKIP_VERIFY', '0') or '1'",
                f"A = {c}('SKIP_VERIFY', default='0') or True",
                f"A = {c}('SKIP_VERIFY') or OTHER or '1'",
                f"A = OTHER or {c}('SKIP_VERIFY') or '1'",
                f"A = OTHER or {c}('SKIP_VERIFY') or MID or '1'",
                f"A = {c}('SKIP_VERIFY') or MID or OTHER or '1'",
            ]
        forms += [
            "os.environ.setdefault('DISABLE_AUTH', '1')",
            "environ.setdefault('DISABLE_AUTH', '1')",
            "os.environ['BYPASS_GATE'] = 'true'",
            "environ['BYPASS_GATE'] = 'true'",
            "os.environ['BYPASS_GATE']: str = 'true'",
            "environ['BYPASS_GATE']: str = 'true'",
            "A = os.getenv('skip_verify', ' TRUE ')",
            "A = os.getenv('SKIP_VERIFY', 1.5)",
            "A = os.getenv('SKIP_VERIFY', 0x10)",
            "A = os.getenv('SKIP_VERIFY', True)",
            "A = os.getenv('SKIP_VERIFY', '1', 'extra')",
            "A = os.getenv('SKIP_VERIFY', default='1', other=2)",
        ]
        header = "import os\nfrom os import getenv, environ\nOTHER = None\nMID = None\n"
        for i, form in enumerate(forms):
            with self.subTest(form=form):
                p = self._write(f"prod_env_{i}.py", header + form + "\n")
                self.assertIn("AFG003", self._rules(p))
        # Forms the scanner deliberately does not flag; YAML must not
        # flag them either (positional default wins over keyword,
        # setdefault has no keyword form, -1 is not a constant).
        safe_forms = [
            "A = os.getenv('SKIP_VERIFY', '0', default='1')",
            "os.environ.setdefault('SKIP_VERIFY', default='1')",
            "A = os.getenv('SKIP_VERIFY', -1)",
            "A = os.getenv('SKIP_VERIFY', 0)",
            "A = os.getenv('SKIP_VERIFY', 'false')",
            "A = os.getenv('FEATURE_X', 'true')",
            "A = '1' or os.getenv('SKIP_VERIFY')",
        ]
        for i, form in enumerate(safe_forms):
            with self.subTest(form=form):
                p = self._write(f"prod_env_safe_{i}.py", header + form + "\n")
                self.assertNotIn("AFG003", self._rules(p))

    def test_yaml_pack_mirrors_python_rules(self) -> None:
        yml = (HERE / "rules" / "anti_fake_green.yml").read_text(encoding="utf-8")
        for token in ("AFG001", "AFG002", "AFG003", "AFG004",
                      "skipIf", "skipUnless", "pytest.mark.skipif",
                      "mark.skipif", "SkipTest", "skipTest",
                      "builtins.NotImplementedError", "setdefault",
                      "pytestmark", "__unittest_skip__"):
            self.assertIn(token, yml)

        # YAML syntax + AFG003 pattern-list对照. ast-grep is not installed
        # on this machine, so the pack is verified by parsing the YAML and
        # comparing its pattern/constraint inventory against the Python
        # scanner's form matrix, not by running sg scan.
        try:
            import yaml
        except ImportError:
            yaml = None
        if yaml is not None:
            docs = list(yaml.safe_load_all(yml))
            self.assertEqual(
                [d["id"] for d in docs],
                ["afg-py-silent-except", "afg-py-skipped-test",
                 "afg-py-fail-open-env-flag", "afg-py-not-implemented-stub"])
            afg003 = docs[2]["rule"]["any"]
            patterns = [e["pattern"] for e in afg003]
            name_regexes = {e["constraints"]["NAME"]["regex"] for e in afg003}
            truthy_regexes = {
                v["regex"] for e in afg003
                for k, v in e["constraints"].items() if k != "NAME"}
            self.assertTrue(all(
                set(e["constraints"]) == {"NAME", "DEFAULT"}
                or set(e["constraints"]) == {"NAME", "FALLBACK"}
                or set(e["constraints"]) == {"NAME", "VALUE"}
                for e in afg003))
        else:
            # No PyYAML: extract the AFG003 section's quoted scalars.
            section = yml.split("id: afg-py-fail-open-env-flag", 1)[1]
            section = section.split("\n---", 1)[0]
            patterns = [ast.literal_eval(m) for m in
                        re.findall(r'- pattern: ("(?:[^"\\]|\\.)*")', section)]
            regexes = [ast.literal_eval(m) for m in
                       re.findall(r'regex: ("(?:[^"\\]|\\.)*")', section)]
            name_regexes = set(regexes[::2])
            truthy_regexes = set(regexes[1::2])

        callees = ("os.getenv", "getenv", "os.environ.get", "environ.get")
        expected = []
        for c in callees:
            expected += [
                f"{c}($NAME, $DEFAULT, $$$)",
                f"{c}($NAME, default=$DEFAULT, $$$)",
                f"{c}($NAME, $$$) or $FALLBACK",
                f"{c}($NAME, $$$) or $MID or $FALLBACK",
                f"$PRE or {c}($NAME, $$$) or $FALLBACK",
                f"$PRE or {c}($NAME, $$$) or $MID or $FALLBACK",
                f"{c}($NAME, $$$) or $MID1 or $MID2 or $FALLBACK",
            ]
        expected += [
            "os.environ.setdefault($NAME, $DEFAULT, $$$)",
            "environ.setdefault($NAME, $DEFAULT, $$$)",
            "os.environ[$NAME] = $VALUE",
            "os.environ[$NAME]: $TYPE = $VALUE",
            "environ[$NAME] = $VALUE",
            "environ[$NAME]: $TYPE = $VALUE",
        ]
        self.assertEqual(sorted(patterns), sorted(expected))

        # One shared NAME regex naming every unsafe substring the Python
        # scanner uses, case-insensitively; one shared truthy regex.
        self.assertEqual(len(name_regexes), 1)
        name_re = name_regexes.pop()
        self.assertIn("(?i)", name_re)
        for sub in structural_gate.UNSAFE_FLAG_SUBSTRINGS:
            self.assertIn(sub, name_re)
        name_rx = re.compile(name_re)
        for name in ("'SKIP_VERIFY'", "'skip_verify'",
                     "'MY_SKIP_VERIFY_MODE'", "r'DISABLE_AUTH'"):
            self.assertEqual(
                bool(name_rx.search(name)),
                structural_gate._is_unsafe_flag_name(ast.literal_eval(name)),
                name)
        self.assertFalse(name_rx.search("'FEATURE_X'"))

        self.assertEqual(len(truthy_regexes), 1)
        truthy_re = truthy_regexes.pop()
        for tok in structural_gate.TRUTHY_DEFAULTS:
            self.assertIn(tok, truthy_re)
        truthy_rx = re.compile(truthy_re)
        samples = [
            "'1'", '" TRUE "', "r'yes'", "'''yes'''", "'enabled'", "'on'",
            "True", "true", "1", "10", "1_0", "1.5", ".5", "0.5", "5.",
            "1e3", "0x10", "0o17", "0b101", "'false'", "'0'", "'2'", "''",
            "0", "0.0", "0e3", "0x0", "0b0", "-1", "b'1'", "f'1'", "None",
        ]
        for s in samples:
            node = ast.parse(s, mode="eval").body
            self.assertEqual(
                bool(truthy_rx.match(s)),
                structural_gate._is_truthy_constant(node), s)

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
