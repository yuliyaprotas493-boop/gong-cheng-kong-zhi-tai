#!/usr/bin/env python3
"""isolated_checks 生产接线测试（MiniMax编码4）。

覆盖两调用点附加字段：succession_probe queue.isolated_queue_plan
交叉核对、alarm_schedule probe.health_summary advisory 摘要。
正常/不一致/畸形输入/模块缺失降级；既有判定不被附加字段改变
由 test_succession_probe / test_alarm_schedule 既有例守。
跑法：python3 scripts/test_isolated_wiring.py
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import alarm_schedule as alarm  # noqa: E402
import succession_probe as probe  # noqa: E402

NOW = datetime(2026, 12, 19, 15, 0, tzinfo=timezone(timedelta(hours=8)))


def item(cid, status, patrol="2026-12-19T14:00:00+08:00", **extra):
    base = {"id": cid, "状态": status, "巡检时间": patrol, "阻塞原因": ""}
    base.update(extra)
    return base


class QueueCrosscheckTest(unittest.TestCase):
    def cross(self, unfinished, dispatchable=0, nominal=0, running=0,
              needed=True, blocked=False, only_unknown=False):
        return probe._isolated_queue_crosscheck(
            unfinished, NOW, dispatchable, nominal, running,
            needed, blocked, only_unknown)

    def test_starved_consistent_and_ranked(self):
        out = self.cross([item("T-B", "阻塞", 阻塞原因="等外部"),
                          item("T-R", "封驳返工"),
                          item("T-P", "待派")],
                         nominal=2, needed=True, blocked=True)
        self.assertTrue(out["ok"])
        self.assertFalse(out["degraded"])
        self.assertTrue(out["consistent"])
        self.assertEqual(out["warning"], "")
        self.assertTrue(out["blocked_compared"])
        self.assertTrue(out["expected_reserve_blocked"])
        self.assertEqual(out["need"], 1)
        self.assertEqual(out["mapped_count"], 2)
        self.assertEqual(out["skipped_by_status"], {"待派": 1})
        # 封驳返工(40+巡检逾期25) > 阻塞(10+25+blocked5)
        self.assertEqual([r["id"] for r in out["ranked_top"]],
                         ["T-R", "T-B"])

    def test_running_consistent_not_needed(self):
        # 刑部审 C1：既有 blocked 不要求 running=0、isolated blocked
        # 以 gap>0 为前提；running=1/disp=0/nominal=2 时既有
        # needed=False/blocked=True，不得假报不一致。
        out = self.cross([item("T-B", "阻塞")], dispatchable=0,
                         nominal=2, running=1,
                         needed=False, blocked=True)
        self.assertTrue(out["consistent"])
        self.assertEqual(out["warning"], "")
        self.assertFalse(out["blocked_compared"])
        self.assertIsNone(out["expected_reserve_blocked"])
        self.assertIn("语义差不报不一致", out["basis"])
        self.assertEqual(out["need"], 0)
        # 五维穷举：既有口径由 assess_from_counts 真派生，
        # consistent 须全 true（分歧只剩明标不比的 blocked）。
        from glm_queue_reserve import assess_from_counts
        for unfinished in range(4):
            for only_unknown in (False, True):
                for disp in range(4):
                    for nominal in range(5):
                        for running in range(4):
                            existing = assess_from_counts(
                                unfinished, only_unknown,
                                ledger_pending=nominal,
                                ledger_running=running,
                                dispatchable_pool_count=disp,
                                nominal_pool_count=nominal)
                            out = self.cross(
                                [item(f"T-{i}", "阻塞")
                                 for i in range(unfinished)],
                                dispatchable=disp, nominal=nominal,
                                running=running,
                                needed=existing["reserve_needed"],
                                blocked=existing["reserve_blocked"],
                                only_unknown=only_unknown)
                            self.assertTrue(
                                out["consistent"],
                                (unfinished, only_unknown, disp,
                                 nominal, running, out))
                            self.assertEqual(out["warning"], "")

    def test_only_unknown_gate_not_false_inconsistent(self):
        out = self.cross([item("T-U", "未知")], needed=False,
                         blocked=False, only_unknown=True)
        self.assertTrue(out["consistent"])
        self.assertFalse(out["expected_reserve_needed"])
        self.assertEqual(out["skipped_by_status"], {"未知": 1})

    def test_inconsistent_named_existing_wins(self):
        out = self.cross([item("T-B", "阻塞")], nominal=0,
                         needed=False, blocked=False)
        self.assertTrue(out["ok"])
        self.assertFalse(out["consistent"])
        self.assertIn("不一致", out["warning"])
        self.assertIn("既有口径为准", out["warning"])

    def test_malformed_items_skipped_not_crash(self):
        out = self.cross([None, "x", {"id": "T-X"},
                          item("T-B", "阻塞", patrol="不是时刻"),
                          item("T-S", "待审", patrol=None)],
                         needed=True, blocked=False)
        self.assertTrue(out["ok"])
        self.assertEqual(out["mapped_count"], 2)
        self.assertEqual(out["skipped_count"], 3)
        self.assertEqual(out["skipped_by_status"], {"<invalid>": 3})

    def test_malformed_counts_degraded(self):
        for bad in (-1, True, 1.5, "0", None):
            out = self.cross([item("T-B", "阻塞")], dispatchable=bad)
            self.assertFalse(out["ok"], bad)
            self.assertTrue(out["degraded"], bad)
            self.assertIsNone(out["consistent"], bad)
            self.assertIn("未做成", out["warning"])

    def test_module_missing_degraded(self):
        saved = sys.modules.get("isolated_checks")
        sys.modules["isolated_checks"] = None
        try:
            out = self.cross([item("T-B", "阻塞")])
        finally:
            if saved is None:
                sys.modules.pop("isolated_checks", None)
            else:
                sys.modules["isolated_checks"] = saved
        self.assertFalse(out["ok"])
        self.assertTrue(out["degraded"])
        self.assertIsNone(out["consistent"])
        self.assertIn("ModuleNotFoundError", out["warning"])


class HealthFieldTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.data = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def write(self, health_age, quota_age):
        for name, key, age in (("health-live.json", "at", health_age),
                               ("quota-live.json", "generatedAt", quota_age)):
            ts = (NOW - timedelta(seconds=age)).isoformat()
            (self.data / name).write_text(
                json.dumps({key: ts}), encoding="utf-8")

    def test_fresh_ok_advisory(self):
        self.write(10, 20)
        out = alarm._isolated_health_field(self.data, NOW)
        self.assertTrue(out["ok"])
        self.assertEqual(out["overall"], "ok")
        self.assertTrue(out["advisory_only"])
        self.assertIn("既有判定", out["basis"])

    def test_stale_levels(self):
        self.write(1000, 4000)
        out = alarm._isolated_health_field(self.data, NOW)
        self.assertEqual((out["alarm"], out["quota"], out["overall"]),
                         ("warn", "expired", "critical"))

    def test_missing_sources_unknown_not_fake_green(self):
        out = alarm._isolated_health_field(self.data, NOW)
        self.assertTrue(out["ok"])
        self.assertEqual(out["overall"], "warn")
        self.assertIsNone(out["health_age_sec"])
        self.assertIsNone(out["quota_age_sec"])

    def test_future_timestamp_unknown(self):
        self.write(-60, -60)
        out = alarm._isolated_health_field(self.data, NOW)
        self.assertEqual(out["overall"], "warn")
        self.assertEqual(out["alarm"], "unknown")

    def test_module_missing_degraded(self):
        self.write(10, 10)
        saved = sys.modules.get("isolated_checks")
        sys.modules["isolated_checks"] = None
        try:
            out = alarm._isolated_health_field(self.data, NOW)
        finally:
            if saved is None:
                sys.modules.pop("isolated_checks", None)
            else:
                sys.modules["isolated_checks"] = saved
        self.assertFalse(out["ok"])
        self.assertTrue(out["degraded"])
        self.assertIsNone(out["overall"])
        self.assertIn("ModuleNotFoundError", out["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
