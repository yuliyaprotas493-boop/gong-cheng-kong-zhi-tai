#!/usr/bin/env python3
"""auto_backlog cap_probe 回归测试（边界/超限/非法参数/CLI）。"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import auto_backlog as ab  # noqa: E402


class TestAutoBacklogCaps(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        items = [
            {"id": f"AUTO-c{i}", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞", "登记id": f"c{i}", "下一动作": "待审"}
            for i in range(3)
        ]
        self.led = self.root / "led.json"
        self.led.write_text(json.dumps({"meta": {"version": 1}, "commitments": items}), encoding="utf-8")
        self.wk = self.root / "wk.json"
        self.wk.write_text(json.dumps({"workers": [
            {"id": f"c{i}", "finishedAt": "2026-12-19T20:00:00+08:00"} for i in range(3)
        ]}), encoding="utf-8")
        self.rd = self.root / "receipts"
        self.rd.mkdir()
        (self.rd / "bad.json").write_text("not json", encoding="utf-8")
        self.now = datetime(2026, 12, 19, 21, 0, tzinfo=ab.CST)

    def tearDown(self):
        self.td.cleanup()

    def test_default_no_caps_ok(self):
        r = ab.triage(str(self.led), str(self.wk), [str(self.rd)], now=self.now)
        self.assertTrue(r["cap_probe"]["ok"])
        self.assertEqual(r["cap_probe"]["exceeded"], [])

    def test_exact_boundary_ok(self):
        r = ab.triage(str(self.led), str(self.wk), [str(self.rd)],
                      now=self.now, cap_auto=3, cap_bad_receipts=1)
        self.assertTrue(r["cap_probe"]["ok"])
        self.assertEqual(r["cap_probe"]["exceeded"], [])

    def test_both_caps_exceeded(self):
        r = ab.triage(str(self.led), str(self.wk), [str(self.rd)],
                      now=self.now, cap_auto=2, cap_bad_receipts=0)
        self.assertFalse(r["cap_probe"]["ok"])
        self.assertEqual(r["cap_probe"]["exceeded"], ["auto_blocked", "bad_receipt_files"])

    def test_rejects_negative_and_bool_caps(self):
        with self.assertRaises(ValueError):
            ab.triage(str(self.led), str(self.wk), [str(self.rd)], now=self.now, cap_auto=-1)
        with self.assertRaises(ValueError):
            ab.triage(str(self.led), str(self.wk), [str(self.rd)], now=self.now, cap_bad_receipts=True)

    def test_cli_cap_flags_and_invalid_exit2(self):
        cmd = [sys.executable, str(HERE / "auto_backlog.py"), "triage",
               "--ledger", str(self.led), "--workers", str(self.wk),
               "--receipts-dir", str(self.rd), "--cap-auto", "2",
               "--cap-bad-receipts", "0", "--json"]
        res = subprocess.run(cmd, text=True, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        doc = json.loads(res.stdout)
        self.assertEqual(doc["cap_probe"]["exceeded"], ["auto_blocked", "bad_receipt_files"])
        bad_cmd = [sys.executable, str(HERE / "auto_backlog.py"), "triage",
                   "--ledger", str(self.led), "--workers", str(self.wk),
                   "--cap-auto", "-1"]
        res2 = subprocess.run(bad_cmd, text=True, capture_output=True)
        self.assertEqual(res2.returncode, 2)


if __name__ == "__main__":
    unittest.main()
