#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

import sansheng


class TestSansheng(unittest.TestCase):
    def test_full_flow(self):
        t = {"title": "x", "stage": "triage"}
        for to in ["planning", "review", "dispatch", "executing", "acceptance", "done"]:
            sansheng.transition(t, to)
        self.assertEqual(t["stage"], "done")
        self.assertEqual(len(t["history"]), 6)

    def test_rejection_needs_reason(self):
        t = {"title": "x", "stage": "review"}
        with self.assertRaises(ValueError):
            sansheng.transition(t, "planning")
        sansheng.transition(t, "planning", reason="没真测证据")
        self.assertEqual(t["rejections"][0]["reason"], "没真测证据")

    def test_illegal_transition(self):
        with self.assertRaises(ValueError):
            sansheng.transition({"stage": "planning"}, "executing")

    def test_small_task_auto(self):
        t = {"stage": "triage"}
        sansheng.transition(t, "executing")
        self.assertEqual(t["stage"], "executing")

    def test_butler_stuck(self):
        now = datetime.now(timezone.utc)
        tasks = [
            {"title": "卡住的", "stage": "executing",
             "lastActivityAt": (now - timedelta(minutes=45)).isoformat()},
            {"title": "在跑的", "stage": "executing",
             "lastActivityAt": (now - timedelta(minutes=2)).isoformat()},
            {"title": "没数据的", "stage": "executing", "lastActivityAt": ""},
        ]
        notes = sansheng.butler_patrol(tasks, now=now)
        kinds = {n["task"]: n["kind"] for n in notes}
        self.assertEqual(kinds, {"卡住的": "stuck", "没数据的": "unknown"})

    def test_snapshot_shape(self):
        with tempfile.TemporaryDirectory() as d:
            s = sansheng.snapshot(d)
        self.assertEqual(s["schema"], "console-sansheng/v1")
        self.assertEqual(len(s["stages"]), 7)
        self.assertEqual(len(s["departments"]), 6)
        self.assertTrue(any(r["role"] == "尚书" for r in s["roles"]))
        self.assertEqual(s["organization"]["seatCount"], 14)
        self.assertEqual(s["organization"]["readyCount"], 0)
        self.assertTrue(s["demo"])

    def test_no_hardcoded_model_occupants(self):
        with tempfile.TemporaryDirectory() as d:
            s = sansheng.snapshot(d)
            roster = json.loads((Path(d) / "organization.json").read_text())
            roster["seats"]["menxia.1"]["displayName"] = "审查员"
            roster["seats"]["menxia.1"]["bindings"] = [{"sourceId": "opaque", "platform": "OpenCode", "model": "test-model", "minEffort": "low", "maxEffort": "high"}]
            (Path(d) / "organization.json").write_text(json.dumps(roster))
            new = sansheng.snapshot(d)
        roles = {r["role"]: r["who"] for r in new["roles"]}
        self.assertEqual(roles["门下"], "审查员（待核验）")
        self.assertEqual(roles["中书"].count("待绑定"), 2)
        self.assertNotIn("opaque", json.dumps(new))
        self.assertNotIn("test-model", json.dumps(new))
        self.assertEqual(new["organization"]["readyCount"], 0)

    def test_real_entry_and_ledger_preservation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ledger = root / "sansheng-ledger.json"
            ledger.write_text(json.dumps({"tasks": [{"id": "old", "stage": "done"}]}))
            original = ledger.read_bytes()
            for _ in range(2):
                p = subprocess.run([sys.executable, sansheng.__file__], env={**os.environ, "CONSOLE_DATA_DIR": d}, capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(ledger.read_bytes(), original)
            s = json.loads((root / "sansheng-live.json").read_text())
            self.assertFalse(s["demo"])
            self.assertEqual(s["tasks"][0]["id"], "old")
            self.assertEqual(s["organization"]["seatCount"], 14)
            (root / "organization.json").write_text("invalid")
            before = (root / "sansheng-live.json").read_bytes()
            p = subprocess.run([sys.executable, sansheng.__file__], env={**os.environ, "CONSOLE_DATA_DIR": d}, capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual((root / "organization.json").read_text(), "invalid")
            self.assertEqual((root / "sansheng-live.json").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
