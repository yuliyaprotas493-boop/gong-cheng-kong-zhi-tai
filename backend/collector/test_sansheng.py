#!/usr/bin/env python3
import unittest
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
        s = sansheng.snapshot()
        self.assertEqual(s["schema"], "console-sansheng/v1")
        self.assertEqual(len(s["stages"]), 7)
        self.assertEqual(len(s["departments"]), 6)
        self.assertTrue(any(r["role"] == "尚书" for r in s["roles"]))


    def test_no_placeholder_seats(self):
        # 2026-12-15 逐人职能名册：6 占位席位必须坐具体人
        placeholders = {"自动分拣", "强模型复核", "调度管家", "账本巡检", "名册看板", "门下复核"}
        whos = [r["who"] for r in sansheng.ROLES] + [d["who"] for d in sansheng.DEPARTMENTS]
        self.assertTrue(placeholders.isdisjoint(whos), whos)
        seats = {r["role"]: r["who"] for r in sansheng.ROLES}
        seats.update({d["dept"]: d["who"] for d in sansheng.DEPARTMENTS})
        self.assertIn("Opus", seats["门下"])
        self.assertIn("GLM-5.3", seats["尚书"])
        self.assertIn("GLM-5.3", seats["户部"])
        self.assertIn("SubQ", seats["吏部"])
        self.assertIn("Opus", seats["刑部"])
        self.assertIn("Muse", seats["太子"])


if __name__ == "__main__":
    unittest.main()
