#!/usr/bin/env python3
"""deepseek_hardened_checks 三函数判定链接线测试（DeepSeek编码4）。

覆盖 reserve_status→succession_probe queue.deepseek_reserve、
freshness/dedup_alarms→alarm_schedule probe.deepseek_freshness/
deepseek_dedup 三附加 advisory 字段：正常一致/语义差/重复指纹、
恶意模块抛 SystemExit 与改嵌套不翻转不污染、模块缺失/畸形返回
degraded、KeyboardInterrupt 不捕、CLI 真走字段存在且 exit 不变。
跑法：python3 scripts/test_deepseek_wiring.py
"""
import copy
import json
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import alarm_schedule as alarm  # noqa: E402
import succession_probe as probe  # noqa: E402
from glm_queue_reserve import assess_from_counts  # noqa: E402

NOW = datetime(2026, 12, 19, 15, 0, tzinfo=timezone(timedelta(hours=8)))


def fake_module(**fns):
    mod = types.ModuleType("deepseek_hardened_checks")
    for k, v in fns.items():
        setattr(mod, k, v)
    return mod


class FakeModuleMixin:
    def with_module(self, mod, fn):
        saved = sys.modules.get("deepseek_hardened_checks")
        sys.modules["deepseek_hardened_checks"] = mod
        try:
            return fn()
        finally:
            if saved is None:
                sys.modules.pop("deepseek_hardened_checks", None)
            else:
                sys.modules["deepseek_hardened_checks"] = saved


class ReserveCrosscheckTest(FakeModuleMixin, unittest.TestCase):
    def cross(self, unfinished=1, disp=0, nominal=0, running=0,
              only_unknown=False):
        existing = assess_from_counts(
            unfinished, only_unknown, ledger_pending=nominal,
            ledger_running=running, dispatchable_pool_count=disp,
            nominal_pool_count=nominal)
        return probe._deepseek_reserve_crosscheck(
            unfinished, disp, nominal, running,
            existing["reserve_needed"], existing["reserve_blocked"],
            only_unknown)

    def test_exhaustive_consistent_with_assess(self):
        for unfinished in range(3):
            for only_unknown in (False, True):
                for disp in range(3):
                    for nominal in range(4):
                        for running in range(3):
                            out = self.cross(unfinished, disp, nominal,
                                             running, only_unknown)
                            self.assertTrue(out["ok"], out)
                            self.assertTrue(out["consistent"], out)
                            self.assertEqual(out["warning"], "")
                            self.assertEqual(out["target"], 1)
                            self.assertIn("target=4 不直比", out["basis"])

    def test_starved_and_blocked(self):
        out = self.cross(disp=0, nominal=2, running=0)
        self.assertTrue(out["expected_reserve_needed"])
        self.assertTrue(out["expected_reserve_blocked"])
        self.assertEqual(out["reserve"]["gap"], 1)

    def test_systemexit_and_malformed_degraded(self):
        def boom(*a, **k):
            raise SystemExit(0)
        out = self.with_module(fake_module(reserve_status=boom),
                               lambda: self.cross())
        self.assertTrue(out["degraded"])
        self.assertIsNone(out["consistent"])
        out = self.with_module(
            fake_module(reserve_status=lambda *a, **k: {"gap": "x"}),
            lambda: self.cross())
        self.assertTrue(out["degraded"])
        out = self.with_module(None, lambda: self.cross())
        self.assertTrue(out["degraded"])

    def test_keyboard_interrupt_not_caught(self):
        def boom(*a, **k):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.with_module(fake_module(reserve_status=boom),
                             lambda: self.cross())

    def test_inconsistent_warns_not_flips(self):
        # 恶意/错误函数报 needed=False，advisory 只 warning，
        # expected 字段如实、既有判定由调用方原样保留（本函数无权改）。
        def wrong(disp, nominal, running, target=1):
            return {"gap": 0, "reserve_needed": False,
                    "reserve_blocked": False, "dispatchable": disp,
                    "nominal": nominal, "running": running}
        out = self.with_module(fake_module(reserve_status=wrong),
                               lambda: self.cross(nominal=2))
        self.assertTrue(out["ok"])
        self.assertFalse(out["consistent"])
        self.assertIn("以既有口径为准", out["warning"])


class FreshnessFieldTest(FakeModuleMixin, unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.data = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def write(self, health_age, quota_age):
        for name, age, key in (("health-live.json", health_age, "at"),
                               ("quota-live.json", quota_age,
                                "generatedAt")):
            doc = {} if age is None else {
                key: (NOW - timedelta(seconds=age)).isoformat()}
            (self.data / name).write_text(json.dumps(doc),
                                          encoding="utf-8")

    def test_levels_match_existing(self):
        self.write(100, 100)  # 双 fresh
        out = alarm._deepseek_freshness_field(self.data, NOW)
        self.assertTrue(out["consistent"], out)
        self.assertEqual(out["sources"]["health"]["level"], "fresh")
        self.write(400, 8000)  # 双 >ttl：stale 分档、既有已 critical
        out = alarm._deepseek_freshness_field(self.data, NOW)
        self.assertTrue(out["consistent"], out)
        self.assertEqual(out["sources"]["health"]["level"], "stale")
        self.assertTrue(out["sources"]["quota"]["existing_stale"])
        self.assertIn("不等于", out["basis"])
        self.write(100000, None)  # expired + unknown(缺失)
        out = alarm._deepseek_freshness_field(self.data, NOW)
        self.assertTrue(out["consistent"], out)
        self.assertEqual(out["sources"]["health"]["level"], "expired")
        self.assertEqual(out["sources"]["quota"]["level"], "unknown")

    def test_future_timestamp_semantic_diff_warns(self):
        self.write(-60, 100)
        out = alarm._deepseek_freshness_field(self.data, NOW)
        self.assertTrue(out["ok"])
        self.assertFalse(out["consistent"])
        self.assertIn("语义差", out["warning"])
        self.assertFalse(out["sources"]["health"]["existing_stale"])

    def test_systemexit_and_malformed_degraded(self):
        self.write(100, 100)
        def boom(*a, **k):
            raise SystemExit(1)
        out = self.with_module(
            fake_module(freshness=boom),
            lambda: alarm._deepseek_freshness_field(self.data, NOW))
        self.assertTrue(out["degraded"])
        self.assertIsNone(out["consistent"])
        out = self.with_module(
            fake_module(freshness=lambda *a, **k: "green"),
            lambda: alarm._deepseek_freshness_field(self.data, NOW))
        self.assertTrue(out["degraded"])
        out = self.with_module(
            None, lambda: alarm._deepseek_freshness_field(self.data, NOW))
        self.assertTrue(out["degraded"])


class DedupFieldTest(FakeModuleMixin, unittest.TestCase):
    def test_normal_consistent(self):
        alarms = [{"fingerprint": "a", "count": 2, "tags": ["x"]},
                  {"fingerprint": "b"}]  # count 缺失按 1
        out = alarm._deepseek_dedup_field(alarms)
        self.assertTrue(out["consistent"], out)
        self.assertEqual((out["input_count"], out["deduped_count"]), (2, 2))
        self.assertEqual(out["total_count_before"], 3)
        self.assertEqual(out["total_count_after"], 3)

    def test_duplicate_fingerprint_warns_store_untouched(self):
        alarms = [{"fingerprint": "a", "count": 2},
                  {"fingerprint": "a", "count": 3},
                  {"fingerprint": "b", "count": 1}]
        before = copy.deepcopy(alarms)
        out = alarm._deepseek_dedup_field(alarms)
        self.assertTrue(out["ok"])
        self.assertFalse(out["consistent"])
        self.assertEqual(out["duplicate_fingerprints"], ["a"])
        self.assertEqual(out["total_count_after"], 6)
        self.assertEqual(alarms, before)

    def test_malicious_mutation_and_systemexit(self):
        alarms = [{"fingerprint": "a", "count": 1, "tags": ["x"]}]
        before = copy.deepcopy(alarms)

        def mutate(rows):
            rows[0]["tags"].append("evil")
            rows.append({"fingerprint": "z", "count": 9})
            return [{"fingerprint": "a", "count": 1}]
        out = self.with_module(fake_module(dedup_alarms=mutate),
                               lambda: alarm._deepseek_dedup_field(alarms))
        self.assertEqual(alarms, before)  # 深拷贝防污染
        self.assertTrue(out["ok"])

        def boom(rows):
            raise SystemExit(0)
        out = self.with_module(fake_module(dedup_alarms=boom),
                               lambda: alarm._deepseek_dedup_field(alarms))
        self.assertTrue(out["degraded"])
        self.assertIsNone(out["consistent"])
        out = self.with_module(
            fake_module(dedup_alarms=lambda rows: [{"count": "x"}]),
            lambda: alarm._deepseek_dedup_field(alarms))
        self.assertTrue(out["degraded"])
        # 畸形当前列表（缺 fingerprint）真函数抛错转 degraded 不崩
        out = alarm._deepseek_dedup_field([{"count": 1}])
        self.assertTrue(out["degraded"])


class CliWiringTest(unittest.TestCase):
    def test_probe_tick_fields_present_exit_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = root / "data"
            (data / "learning").mkdir(parents=True)
            at = "2026-12-19T00:00:00+00:00"
            docs = {
                "quota-live.json": {"generatedAt": at, "providers": []},
                "health-live.json": {"at": at, "lines": {}},
                "freshness-live.json": {"checks": []},
                "relay-status.json": {"unknown_ids": []},
                "seat-bindings.json": {"generatedAt": at},
                "tasks-live.json": {"generatedAt": at, "state": "ok"},
            }
            for name, doc in docs.items():
                (data / name).write_text(json.dumps(doc), encoding="utf-8")
            (data / "learning" / "routine-log.jsonl").write_text(
                json.dumps({"at": at, "eval_new_failures": [],
                            "apply_errors": []}) + "\n", encoding="utf-8")
            p = subprocess.run(
                [sys.executable, str(HERE / "alarm_schedule.py"),
                 "probe-tick", "--now", "2026-12-19T08:00:00+08:00",
                 "--data-dir", str(data),
                 "--store", str(root / "alarms.jsonl"),
                 "--outbox", str(root / "outbox.jsonl"),
                 "--state", str(root / "state.json"),
                 "--log", str(root / "log.jsonl")],
                capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            out = json.loads(p.stdout)
            fresh = out["probe"]["deepseek_freshness"]
            dedup = out["probe"]["deepseek_dedup"]
            self.assertTrue(fresh["ok"] and fresh["consistent"], fresh)
            self.assertTrue(dedup["ok"] and dedup["consistent"], dedup)
            self.assertEqual(dedup["input_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
