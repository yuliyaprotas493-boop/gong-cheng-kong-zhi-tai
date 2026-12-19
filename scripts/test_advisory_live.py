#!/usr/bin/env python3
"""advisory_live 生成器单测（DeepSeek编码5）：正常/degraded/形状坏。

注入假 probe/alarm 源，不跑真探针、不写真 store/账本。
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import advisory_live as adv  # noqa: E402

AT = datetime(2026, 12, 19, 14, 45, tzinfo=timezone.utc)


def ok_section(**kw):
    return {"advisory_only": True, "ok": True, "degraded": False,
            "consistent": True, "warning": "", **kw}


def good_probe():
    return ({"deepseek_reserve": ok_section(reserve={"gap": 1}),
             "isolated_queue_plan": ok_section(
                 ranked_top=[{"id": "AUTO-x", "score": 1}])},
            {"wake_agent": True, "reserve_needed": True}, 1)


def good_alarm():
    return {"deepseek_freshness": ok_section(sources={}),
            "deepseek_dedup": ok_section(
                input_count=2, duplicate_fingerprints=["abc"],
                duplicate_fingerprint_count=0),
            "isolated_health_summary": {
                "advisory_only": True, "ok": True, "degraded": False,
                "overall": "ok", "alarm": "fresh", "quota": "fresh"}}


class AdvisoryLiveTest(unittest.TestCase):
    def collect(self, probe_fn=good_probe, alarm_fn=good_alarm):
        return adv.collect(AT, Path("/nonexistent-data"),
                           probe_fn=probe_fn, alarm_fn=alarm_fn)

    def test_ok_state_and_stripping(self):
        doc = self.collect()
        self.assertEqual(doc["schema"], "advisory-live/v1")
        self.assertEqual(doc["state"], "ok")
        self.assertFalse(doc["degraded"])
        self.assertEqual(doc["reasons"], [])
        self.assertIn("附加核对·非批准", doc["note"])
        # ranked_top id 剥掉只留计数、指纹列表剥掉
        self.assertNotIn("ranked_top", doc["isolated_queue_plan"])
        self.assertEqual(doc["isolated_queue_plan"]["ranked_top_count"], 1)
        self.assertNotIn("duplicate_fingerprints", doc["deepseek_dedup"])
        # health 段无 consistent 归一 null（不直比，不是核过）
        self.assertIsNone(doc["isolated_health_summary"]["consistent"])
        self.assertEqual(doc["authoritative"]["reserve_needed"], True)

    def test_probe_failure_degraded_not_empty(self):
        def boom():
            raise RuntimeError("exit=2 账本损坏")
        doc = self.collect(probe_fn=boom)
        self.assertEqual(doc["state"], "degraded")
        self.assertTrue(doc["deepseek_reserve"]["degraded"])
        self.assertIsNone(doc["deepseek_reserve"]["consistent"])
        self.assertIsNone(doc["authoritative"])
        self.assertTrue(any("succession_probe" in r
                            for r in doc["reasons"]))
        # alarm 段不受连坐
        self.assertFalse(doc["deepseek_dedup"]["degraded"])

    def test_alarm_failure_and_systemexit_degraded(self):
        def boom():
            raise SystemExit(3)
        doc = self.collect(alarm_fn=boom)
        self.assertEqual(doc["state"], "degraded")
        for name in ("deepseek_freshness", "deepseek_dedup",
                     "isolated_health_summary"):
            self.assertTrue(doc[name]["degraded"], name)
            self.assertIsNone(doc[name]["consistent"], name)

    def test_bad_shapes_fail_closed(self):
        def bad_probe():
            return ({"deepseek_reserve": {"ok": True},
                     "isolated_queue_plan": "不是对象"},
                    {"wake_agent": False}, 0)
        def bad_alarm():
            return {"deepseek_freshness": ok_section(consistent="yes"),
                    "deepseek_dedup": ok_section(warning=42),
                    "isolated_health_summary": {
                        "advisory_only": True, "ok": True,
                        "degraded": True}}
        doc = self.collect(probe_fn=bad_probe, alarm_fn=bad_alarm)
        self.assertEqual(doc["state"], "degraded")
        for name in adv.SECTIONS:
            self.assertTrue(doc[name]["degraded"], name)
            self.assertFalse(doc[name]["ok"], name)

    def test_inconsistent_is_warning_not_degraded(self):
        def probe():
            got, auth, rc = good_probe()
            got["deepseek_reserve"] = ok_section(
                consistent=False, warning="与既有 assess 不一致")
            return got, auth, rc
        doc = self.collect(probe_fn=probe)
        self.assertEqual(doc["state"], "ok")
        self.assertFalse(doc["deepseek_reserve"]["consistent"])

    def test_ok_consistent_matrix_fail_closed(self):
        # 12 组合矩阵（刑部条件1返工）：合法形仅 (ok,¬degraded,*)
        # / (¬ok,degraded,null) / (¬ok,¬degraded,null)不适用；
        # ok&&degraded 与 ¬ok&&consistent非null 全转 degraded。
        legal = {(True, False, True), (True, False, False),
                  (True, False, None), (False, True, None),
                  (False, False, None)}
        for ok in (True, False):
            for degraded in (True, False):
                for consistent in (True, False, None):
                    raw = {"advisory_only": True, "ok": ok,
                           "degraded": degraded,
                           "consistent": consistent, "warning": "w"}
                    section, reason = adv._check_section("s", raw)
                    if (ok, degraded, consistent) in legal:
                        self.assertIsNone(reason, raw)
                        self.assertEqual(section["consistent"],
                                         consistent, raw)
                    else:
                        self.assertIsNotNone(reason, raw)
                        self.assertTrue(section["degraded"], raw)
                        self.assertFalse(section["ok"], raw)
                        self.assertIsNone(section["consistent"], raw)

    def test_contradictory_section_degrades_whole_doc(self):
        # 刑部探针形：ok=false/degraded=false/consistent=true
        def probe():
            got, auth, rc = good_probe()
            got["deepseek_reserve"] = {
                "advisory_only": True, "ok": False, "degraded": False,
                "consistent": True, "warning": ""}
            return got, auth, rc
        doc = self.collect(probe_fn=probe)
        self.assertEqual(doc["state"], "degraded")
        self.assertTrue(doc["deepseek_reserve"]["degraded"])
        self.assertIsNone(doc["deepseek_reserve"]["consistent"])
        self.assertTrue(any("ok/consistent 矛盾" in r
                            for r in doc["reasons"]))

    def test_not_applicable_section_passthrough_with_warning(self):
        def probe():
            got, auth, rc = good_probe()
            got["deepseek_reserve"] = {
                "advisory_only": True, "ok": False, "degraded": False,
                "consistent": None,
                "warning": "账本未启用，deepseek reserve_status "
                           "交叉核对不适用"}
            return got, auth, rc
        doc = self.collect(probe_fn=probe)
        self.assertEqual(doc["state"], "ok")
        self.assertFalse(doc["deepseek_reserve"]["ok"])
        self.assertIn("不适用", doc["deepseek_reserve"]["warning"])

    def test_missing_store_dedup_degraded_no_zero(self):
        with tempfile.TemporaryDirectory() as td:
            sections = adv._alarm_sections(
                Path(td), Path(td) / "no-store.jsonl", AT)
        self.assertTrue(sections["deepseek_dedup"]["degraded"])
        self.assertIn("不存在", sections["deepseek_dedup"]["warning"])

    def test_scrub_home_paths(self):
        home = str(Path.home())
        self.assertNotIn(home, adv._scrub(f"{home}/workspace/x.json"))
        self.assertNotIn(home, json.dumps(
            adv._scrub({"w": [f"{home}/a"]})))

    def test_cli_writes_doc_exit_by_state(self):
        # 真 CLI 路径：data-dir 隔离 + store 缺失 -> degraded exit1 档在
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "advisory-live.json"
            rc = adv.main(["--data-dir", td, "--out", str(out),
                           "--store", str(Path(td) / "none.jsonl"),
                           "--now", "2026-12-19T14:45:00+00:00",
                           "--timeout", "5"])
            doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertIn(rc, (0, 1))
        self.assertEqual(doc["schema"], "advisory-live/v1")
        self.assertEqual(rc, 1 if doc["degraded"] else 0)
        # store 缺失必 degraded 明标，不假报正常
        self.assertTrue(doc["deepseek_dedup"]["degraded"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
