#!/usr/bin/env python3
"""receipt_sanitize 单测：变异负控 + 整批原子性 + 退出码。
运行：python3 scripts/test_receipt_sanitize.py（unittest，隔离临时目录）"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "receipt_sanitize.py"
_SL = "/"
_BS = chr(92)
HOME = _SL + "home" + _SL
USERS = _SL + "Users" + _SL


def receipt(**over):
    base = {"schema": "console-receipt/v1", "kind": "receipt",
            "seat": "xingbu", "task_id": "t-1",
            "at": "2026-12-19T00:00:00+08:00", "result": "pass",
            "evidence": [], "notes": ""}
    base.update(over)
    return base


class ReceiptSanitizeTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.home = root / "homebase"
        self.evidence = self.home / "workspace" / "proj" / "报告.md"
        self.evidence.parent.mkdir(parents=True)
        self.evidence.write_text("x", encoding="utf-8")
        self.repo = root / "repo"
        (self.repo / "receipts").mkdir(parents=True)
        self.abs_ev = HOME + "alice" + _SL + "workspace/proj/报告.md"

    def tearDown(self):
        self.td.cleanup()

    def write(self, name, obj):
        p = self.repo / "receipts" / name
        p.write_text(obj if isinstance(obj, str)
                     else json.dumps(obj, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        return p

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args,
             "--repo-root", str(self.repo), "--home-root", str(self.home)],
            capture_output=True, text=True)

    def test_check_hits_real_shape_no_echo(self):
        self.write("a.json", receipt(evidence=[self.abs_ev]))
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("a.json:", r.stdout)
        self.assertNotIn("alice", r.stdout)  # 不回显用户段

    def test_check_clean_placeholder_and_relative(self):
        self.write("a.json", receipt(
            evidence=["workspace/proj/报告.md",
                      HOME + "demo/workspace/proj/报告.md"],
            notes="分数 1/2、占比 17%、穿越 workspace/user/../proj"))
        self.assertEqual(self.run_cli("check").returncode, 0)

    def test_fix_relative_judge_unchanged_idempotent(self):
        p = self.write("a.json", receipt(
            evidence=[self.abs_ev],
            notes="家目录 " + HOME + "alice 见 " + self.abs_ev + "。"))
        before = json.loads(p.read_text(encoding="utf-8"))
        r = self.run_cli("fix")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(after["evidence"], ["workspace/proj/报告.md"])
        self.assertTrue((self.home / after["evidence"][0]).exists())
        self.assertIn("家目录 本机家目录", after["notes"])
        self.assertTrue(after["notes"].endswith("报告.md。"))
        for k in ("task_id", "seat", "result", "at", "schema", "kind"):
            self.assertEqual(before[k], after[k])
        self.assertEqual(self.run_cli("check").returncode, 0)
        snapshot = p.read_bytes()
        self.assertEqual(self.run_cli("fix").returncode, 0)
        self.assertEqual(p.read_bytes(), snapshot)  # 幂等

    def test_fix_batch_atomic_on_unsafe(self):
        good = self.write("good.json", receipt(evidence=[self.abs_ev]))
        bad = self.write("bad.json", receipt(
            evidence=[HOME + "alice/secret.txt"]))
        good_before, bad_before = good.read_bytes(), bad.read_bytes()
        r = self.run_cli("fix")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(good.read_bytes(), good_before)  # 整批不改
        self.assertEqual(bad.read_bytes(), bad_before)

    def test_unsafe_variants_still_blocked(self):
        variants = {
            "traversal": receipt(evidence=[self.abs_ev.replace(
                "workspace/proj", "workspace/../secret")]),
            "url": receipt(notes="https://example.com" + self.abs_ev),
            "missing": receipt(evidence=[HOME + "alice/workspace/proj/无.md"]),
            "judge": receipt(task_id=HOME + "alice/workspace/proj"),
            "root": receipt(evidence=[_SL + "root" + _SL + "workspace/proj/报告.md"]),
        }
        for name, obj in variants.items():
            with self.subTest(name=name):
                p = self.write("v.json", obj)
                before = p.read_bytes()
                self.assertEqual(self.run_cli("check", str(p)).returncode, 1)
                self.assertEqual(self.run_cli("fix", str(p)).returncode, 1)
                self.assertEqual(p.read_bytes(), before)

    def test_windows_and_users_prefix(self):
        win = "C:" + _BS + "Users" + _BS + "Alice" + _BS + "workspace" \
            + _BS + "proj" + _BS + "报告.md"
        mac = USERS + "alice/workspace/proj/报告.md"
        p = self.write("a.json", receipt(evidence=[win, mac]))
        self.assertEqual(self.run_cli("fix", str(p)).returncode, 0)
        after = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(after["evidence"],
                         ["workspace/proj/报告.md"] * 2)

    def test_bare_root_and_bare_home(self):
        p = self.write("a.json", receipt(
            notes="根 " + HOME + " 与家 " + HOME + "alice 讨论"))
        self.assertEqual(self.run_cli("check", str(p)).returncode, 1)
        self.assertEqual(self.run_cli("fix", str(p)).returncode, 0)
        after = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(after["notes"], "根 本机家目录 与家 本机家目录 讨论")

    def test_invalid_json_and_missing_path_exit2(self):
        p = self.write("bad.json", "{not json")
        self.assertEqual(self.run_cli("check", str(p)).returncode, 2)
        self.assertEqual(
            self.run_cli("check", str(self.repo / "receipts" / "无.json")
                         ).returncode, 2)

    def test_explicit_dir_and_file(self):
        self.write("a.json", receipt(evidence=[self.abs_ev]))
        self.assertEqual(
            self.run_cli("check", str(self.repo / "receipts")).returncode, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
