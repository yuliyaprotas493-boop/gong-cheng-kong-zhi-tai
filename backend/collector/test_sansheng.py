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
        self.assertNotIn("demo", s)
        self.assertEqual(s["ledgerStatus"], "missing")
        self.assertEqual(s["tasks"], [])
        self.assertTrue(all(st["count"] is None for st in s["stages"]))
        self.assertEqual(s["resources"]["state"], "unconfigured")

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
            self.assertNotIn("demo", s)
            self.assertEqual(s["tasks"][0]["id"], "old")
            self.assertEqual(s["organization"]["seatCount"], 14)
            (root / "organization.json").write_text("invalid")
            before = (root / "sansheng-live.json").read_bytes()
            p = subprocess.run([sys.executable, sansheng.__file__], env={**os.environ, "CONSOLE_DATA_DIR": d}, capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual((root / "organization.json").read_text(), "invalid")
            self.assertEqual((root / "sansheng-live.json").read_bytes(), before)

    def test_corrupt_ledger_is_unknown_not_fabricated(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sansheng-ledger.json"
            for raw in ("bad json", '{"tasks":[null]}', '{"tasks":[{"id":"x","stage":"unknown"}]}',
                        '{"tasks":[{"id":"x","stage":"done"},{"id":"x","stage":"done"}]}'):
                p.write_text(raw)
                out = sansheng.snapshot(d)
                self.assertEqual(out["ledgerStatus"], "invalid")
                self.assertEqual(out["tasks"], [])
                self.assertTrue(all(st["count"] is None for st in out["stages"]))
                self.assertEqual(p.read_text(), raw)

    def test_empty_valid_ledger_is_distinct_from_missing(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "sansheng-ledger.json").write_text('{"tasks":[]}')
            out = sansheng.snapshot(d)
        self.assertEqual(out["ledgerStatus"], "loaded")
        self.assertTrue(all(st["count"] == 0 for st in out["stages"]))

    def test_unknown_activity_times_are_not_healthy(self):
        now = datetime.now(timezone.utc)
        tasks = [{"stage": "executing", "title": "naive", "lastActivityAt": "2026-12-16T10:00:00"},
                 {"stage": "executing", "title": "future", "lastActivityAt": (now + timedelta(hours=1)).isoformat()}]
        self.assertEqual([n["kind"] for n in sansheng.butler_patrol(tasks, now=now)], ["unknown", "unknown"])

    def test_snapshot_caps_lists_for_ingest(self):
        # 空间 ingest schema tasks/rejections/patrol 上限 500：超限
        # 整类拒收曾致 console_live.sansheng 停更约 10 小时。投影
        # 未完成优先、stages 计数全量、截断明标 note/tasksTotal。
        with tempfile.TemporaryDirectory() as d:
            tasks = [{"id": f"done-{i}", "title": f"已完成{i}",
                      "stage": "done",
                      "lastActivityAt": f"2026-12-19T{i % 24:02d}:00:00+00:00",
                      "rejections": [{"reason": "驳", "at": "2026-12-19T00:00:00+00:00"}]}
                     for i in range(600)]
            tasks += [{"id": f"run-{i}", "title": f"执行中{i}",
                       "stage": "executing", "lastActivityAt": ""}
                      for i in range(3)]
            (Path(d) / "sansheng-ledger.json").write_text(
                json.dumps({"tasks": tasks}))
            out = sansheng.snapshot(d)
        self.assertEqual(len(out["tasks"]), 500)
        self.assertEqual(out["tasksTotal"], 603)
        self.assertTrue(out["tasksTruncated"])
        self.assertEqual({t["id"] for t in out["tasks"]
                          if t["stage"] == "executing"},
                         {"run-0", "run-1", "run-2"})
        counts = {s["key"]: s["count"] for s in out["stages"]}
        self.assertEqual(counts["done"], 600)
        self.assertEqual(counts["executing"], 3)
        self.assertEqual(len(out["rejections"]), 500)
        self.assertIn("500/603", out["note"])

    def test_resource_projection_no_model_or_source_ids(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            mr, cfg = sansheng.model_resources, sansheng.resource_config
            sources = {"version": 1, "sources": [{"id": "private-source", "adapter": "opencode", "platform": "OpenCode",
                "quotaPool": "private-pool", "funding": "free", "models": [{"id": "private-model", "effortOrder": ["low", "high"], "capabilities": ["text"]}]}]}
            rev = cfg.change(root, mr, cfg.snapshot(root, mr)[3], sources=sources)
            routes = [{"sourceId": "private-source", "platform": "OpenCode", "model": "private-model", "minEffort": "low", "maxEffort": "high"}]
            rev = cfg.change(root, mr, rev, seat="bing.1", bindings=routes)
            cfg.change(root, mr, rev, agent_pool={"maxConcurrent": 12, "bindings": routes})
            out = sansheng.snapshot(d)
            self.assertEqual(out["resources"]["boundSeatCount"], 1)
            self.assertEqual(out["resources"]["agentLimit"], 12)
            self.assertFalse(out["resources"]["promptVerified"])
            self.assertNotIn("private-", json.dumps(out))
            self.assertFalse((root / "resource-receipts").exists())
            (root / "model-sources.json").write_text("invalid")
            out = sansheng.snapshot(d)
            self.assertEqual(out["resources"]["state"], "unknown")
            self.assertEqual(out["organization"]["seatCount"], 14)


if __name__ == "__main__":
    unittest.main()
