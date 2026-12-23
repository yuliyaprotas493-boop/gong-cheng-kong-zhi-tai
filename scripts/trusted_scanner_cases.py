"""Structural scanner and YAML parity cases shared by verifier regressions."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import structural_gate

HERE = Path(__file__).resolve().parent


class StructuralScannerCases:
    """Uses the temporary file fixture of TestReworkRegressions."""

    def _rules(self, path: Path) -> set:
        res = structural_gate.scan_paths([path])
        return {f["rule"] for f in res["findings"]}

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
