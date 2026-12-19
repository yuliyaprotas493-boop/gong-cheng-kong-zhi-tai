#!/usr/bin/env python3
"""deepseek_hardened_checks 四函数硬化点 + CLI 三态测试。"""
import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "deepseek_hardened_checks", HERE / "deepseek_hardened_checks.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class ReserveTests(unittest.TestCase):
    def test_type_and_negative(self):
        for bad in (True, 1.0, "1", None, [1]):
            for kw in ("dispatchable", "nominal", "running", "target"):
                args = {"dispatchable": 0, "nominal": 0, "running": 0, kw: bad}
                with self.subTest(kw=kw, bad=bad), self.assertRaises(ValueError):
                    m.reserve_status(**args)
        with self.assertRaises(ValueError):
            m.reserve_status(-1, 0, 0)

    def test_target_zero(self):
        r = m.reserve_status(0, 3, 0, 0)
        self.assertEqual((r["gap"], r["reserve_needed"], r["reserve_blocked"]),
                         (0, False, True))
        self.assertTrue(m.reserve_status(0, 0, 0)["reserve_needed"])


class ReceiptTests(unittest.TestCase):
    def good(self, **kw):
        r = {"schema": "console-receipt/v1", "task_id": "t", "seat": "s",
             "result": "pass", "evidence": ["logs/a.json"]}
        r.update(kw)
        return r

    def test_bad_evidence(self):
        for bad in ("C:\\x", "\\\\server\\x", "a\\..\\b", "~/x", "~", "C:/x",
                    "C:x", "http://x", "file:///x", " a.md", "a.md\t",
                    " a.md", "a\x01b", "a\x7fb", "a\x85b", "../x",
                    "a/../b", "/x", "", 123, None):
            with self.subTest(bad=bad):
                self.assertNotEqual(
                    m.check_receipt(self.good(evidence=[bad]), "t", "s"), [])

    def test_good_evidence_and_results(self):
        for ev in ("./summary.md", "docs/a:b.md", "a..b", "a/..hidden/f"):
            self.assertEqual(m.check_receipt(self.good(evidence=[ev]), "t", "s"), [])
        for result in ("pass", "conditional", "reject", "通过", "有条件通过", "封驳"):
            self.assertEqual(m.check_receipt(self.good(result=result), "t", "s"), [])

    def test_accumulate(self):
        errors = m.check_receipt(self.good(schema="x", task_id="y"), "t", "s")
        self.assertEqual(len(errors), 2)


class FreshnessTests(unittest.TestCase):
    def test_special_ages(self):
        self.assertEqual(m.freshness(math.nan), "unknown")
        self.assertEqual(m.freshness(math.inf), "expired")
        self.assertEqual(m.freshness(-math.inf), "unknown")
        self.assertEqual(m.freshness(None), "unknown")
        self.assertEqual(m.freshness(-0.0), "fresh")

    def test_bad_types_and_ttl(self):
        for fn in (lambda: m.freshness(True), lambda: m.freshness("1"),
                   lambda: m.freshness(0, ttl=True), lambda: m.freshness(0, ttl="60"),
                   lambda: m.freshness(0, ttl=None), lambda: m.freshness(0, ttl=math.nan),
                   lambda: m.freshness(0, ttl=math.inf), lambda: m.freshness(0, ttl=0),
                   lambda: m.freshness(None, ttl=0), lambda: m.freshness(math.nan, ttl=-1)):
            with self.assertRaises(ValueError):
                fn()

    def test_boundaries(self):
        self.assertEqual(m.freshness(60, ttl=60), "fresh")
        self.assertEqual(m.freshness(180, ttl=60), "stale")
        self.assertEqual(m.freshness(180.1, ttl=60), "expired")


class DedupTests(unittest.TestCase):
    def test_nested_isolation(self):
        src = [{"fingerprint": "a", "tags": ["x"], "meta": {"n": 1}, "count": 2},
               {"fingerprint": "a", "count": 3}]
        out = m.dedup_alarms(src)
        out[0]["tags"].append("y")
        out[0]["meta"]["n"] = 9
        self.assertEqual(src[0]["tags"], ["x"])
        self.assertEqual(src[0]["meta"], {"n": 1})
        self.assertEqual(out[0]["count"], 5)
        self.assertIsNot(out[0], src[0])

    def test_bad_inputs(self):
        for fn in (lambda: m.dedup_alarms(None), lambda: m.dedup_alarms(()),
                   lambda: m.dedup_alarms([{"fingerprint": []}]),
                   lambda: m.dedup_alarms([{"fingerprint": {}}]),
                   lambda: m.dedup_alarms([{"count": 1}]),
                   lambda: m.dedup_alarms([{"fingerprint": "a", "count": "1"}]),
                   lambda: m.dedup_alarms([{"fingerprint": "a", "count": 1.0}]),
                   lambda: m.dedup_alarms([{"fingerprint": "a", "count": -1}]),
                   lambda: m.dedup_alarms([{"fingerprint": "a", "count": True}]),
                   lambda: m.dedup_alarms(["x"])):
            with self.assertRaises(ValueError):
                fn()
        self.assertEqual(m.dedup_alarms([{"fingerprint": "a", "count": 0}])[0]["count"], 0)
        self.assertEqual(m.dedup_alarms([]), [])


class CliTests(unittest.TestCase):
    def run_cli(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, str(HERE / "deepseek_hardened_checks.py"), *args],
            capture_output=True, text=True, cwd=cwd)

    def test_deep_nested_json(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "deep.json"
            p.write_text('{"a":' * 20000 + "1" + "}" * 20000, encoding="utf-8")
            r = self.run_cli("check-receipt", str(p),
                             "--task-id", "t", "--seat", "s")
            self.assertEqual(r.returncode, 2)
            self.assertIn("无法判定: JSON 嵌套过深", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_duplicate_equals_forms(self):
        good = {"schema": "console-receipt/v1", "task_id": "t", "seat": "s",
                "result": "reject", "evidence": ["a.md"]}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "r.json"
            p.write_text(json.dumps(good), encoding="utf-8")
            for args in (
                ["--task-id=t", "--task-id=x", "--seat=s"],
                ["--task-id=t", "--seat=s", "--seat=x"],
                ["--task-id=t", "--task-id=x", "--seat=s", "--seat=x"],
                ["--task-id", "t", "--task-id", "x", "--seat", "s"],
                ["--task-id", "t", "--task-id=x", "--seat", "s"],
                ["--task-id=t", "--seat", "s", "--seat=x"],
                ["--task-id=t", "--seat=s", "--seat", "x"],
            ):
                with self.subTest(args=args):
                    self.assertEqual(
                        self.run_cli("check-receipt", str(p), *args).returncode, 2)
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id=t", "--seat=s").returncode, 0)
            literal = {**good, "seat": "--task-id=x"}
            p.write_text(json.dumps(literal), encoding="utf-8")
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id=t",
                "--seat=--task-id=x").returncode, 0)
            dashfile = Path(td) / "--task-id=x"
            dashfile.write_text(json.dumps(good), encoding="utf-8")
            self.assertEqual(self.run_cli(
                "check-receipt", "--task-id", "t", "--seat", "s", "--",
                "--task-id=x", cwd=td).returncode, 0)

    def test_no_abbreviations(self):
        good = {"schema": "console-receipt/v1", "task_id": "t", "seat": "s",
                "result": "reject", "evidence": ["a.md"]}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "r.json"
            p.write_text(json.dumps(good), encoding="utf-8")
            for args in (
                ["check-receipt", str(p), "--task", "t", "--seat", "s"],
                ["check-receipt", str(p), "--task-id", "t", "--sea", "s"],
                ["--sel"],
                ["check-receipt", str(p), "--task-id", "t", "--seat", "s",
                 "--sel"],
            ):
                with self.subTest(args=args):
                    self.assertEqual(self.run_cli(*args).returncode, 2)
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id", "t", "--seat", "s").returncode, 0)
            self.assertEqual(self.run_cli("--selftest").returncode, 0)

    def test_selftest(self):
        r = self.run_cli("--selftest")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PASS", r.stdout)

    def test_three_states(self):
        good = {"schema": "console-receipt/v1", "task_id": "t", "seat": "s",
                "result": "reject", "evidence": ["a.md"]}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "r.json"
            p.write_text(json.dumps(good), encoding="utf-8")
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id", "t", "--seat", "s").returncode, 0)
            r1 = self.run_cli("check-receipt", str(p), "--task-id", "x", "--seat", "s")
            self.assertEqual(r1.returncode, 1)
            self.assertIn("task_id", r1.stderr)
            self.assertEqual(self.run_cli("check-receipt", str(p)).returncode, 2)
            self.assertEqual(self.run_cli(
                "check-receipt", str(Path(td) / "nope.json"),
                "--task-id", "t", "--seat", "s").returncode, 2)
            p.write_text("{bad", encoding="utf-8")
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id", "t", "--seat", "s").returncode, 2)
            p.write_text('{"a":1,"a":2}', encoding="utf-8")
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id", "t", "--seat", "s").returncode, 2)
            p.write_text('{"x":{"a":1,"a":2}}', encoding="utf-8")
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id", "t", "--seat", "s").returncode, 2)
            p.write_text("[1,2]", encoding="utf-8")
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id", "t", "--seat", "s").returncode, 1)
            p.write_text(json.dumps(good), encoding="utf-8")
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id", "", "--seat", "s").returncode, 2)
            self.assertEqual(self.run_cli(
                "check-receipt", str(p), "--task-id", "t", "--task-id", "t",
                "--seat", "s").returncode, 2)
            self.assertEqual(self.run_cli("--selftest", "check-receipt").returncode, 2)
            self.assertEqual(self.run_cli().returncode, 2)


if __name__ == "__main__":
    unittest.main()
