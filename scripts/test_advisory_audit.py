#!/usr/bin/env python3
"""advisory_audit 只读审计器单测（DeepSeek编码6）。

临时文件注入，不读不写生产供给。覆盖：正常/过期/缺失/坏JSON/
schema错/段矛盾/state不一致/含本机路径/未来时间戳，及
consistent=false、degraded 段、指纹样式、用法错、只读不写档。
"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import advisory_audit as aud  # noqa: E402

NOW = datetime(2026, 12, 19, 15, 0, tzinfo=timezone.utc)


def ok_section(**kw):
    return {"advisory_only": True, "ok": True, "degraded": False,
            "consistent": True, "warning": "", **kw}


def good_doc():
    doc = {"schema": "advisory-live/v1",
           "generatedAt": (NOW - timedelta(seconds=30)).isoformat(),
           "state": "ok", "degraded": False, "reasons": [],
           "advisory_only": True, "note": "附加核对·非批准",
           "authoritative": {"reserve_needed": True},
           "sources": {"succession_probe": {"ok": True, "exit": 1}}}
    for name in aud.SECTIONS:
        doc[name] = ok_section()
    doc["isolated_health_summary"]["consistent"] = None
    return doc


class AdvisoryAuditTest(unittest.TestCase):
    def run_doc(self, doc, max_age=300):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "advisory-live.json"
            p.write_text(json.dumps(doc, ensure_ascii=False),
                         encoding="utf-8")
            before = p.read_bytes()
            summary, rc = aud.audit(p, max_age, NOW)
            self.assertEqual(p.read_bytes(), before)  # 只读不写档
            return summary, rc

    def test_ok(self):
        s, rc = self.run_doc(good_doc())
        self.assertEqual((s["state"], rc), ("ok", 0))
        self.assertEqual(s["age_sec"], 30)
        self.assertEqual(s["sections"]["present"], 5)
        self.assertEqual(s["sections"]["consistent_true"], 4)
        self.assertEqual(s["sections"]["consistent_null"], 1)
        self.assertEqual(s["warnings"], [])

    def test_stale(self):
        doc = good_doc()
        doc["generatedAt"] = (NOW - timedelta(seconds=301)).isoformat()
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("stale", 1))
        self.assertTrue(s["stale"])

    def test_missing(self):
        s, rc = aud.audit("/nonexistent-dir/advisory-live.json", 300, NOW)
        self.assertEqual((s["state"], rc), ("missing", 2))

    def test_bad_json_and_non_object(self):
        with tempfile.TemporaryDirectory() as td:
            for raw in ("{坏", "", "[1,2]", '"x"'):
                p = Path(td) / "advisory-live.json"
                p.write_text(raw, encoding="utf-8")
                s, rc = aud.audit(p, 300, NOW)
                self.assertEqual((s["state"], rc), ("invalid", 2), raw)

    def test_schema_and_advisory_only_wrong(self):
        for mutate in (lambda d: d.update(schema="advisory-live/v2"),
                       lambda d: d.update(advisory_only=False),
                       lambda d: d.pop("deepseek_dedup"),
                       lambda d: d["deepseek_dedup"].update(ok="yes")):
            doc = good_doc()
            mutate(doc)
            s, rc = self.run_doc(doc)
            self.assertEqual((s["state"], rc), ("invalid", 2))

    def test_section_contradictions(self):
        # ok/degraded 同真；ok=false 却 consistent 非 null（批5假绿形）
        for sec in ({"ok": True, "degraded": True, "consistent": None},
                    {"ok": False, "degraded": False, "consistent": True},
                    {"ok": False, "degraded": True, "consistent": False}):
            doc = good_doc()
            doc["deepseek_reserve"].update(sec)
            doc.update(state="degraded", degraded=True,
                       reasons=["x"])
            s, rc = self.run_doc(doc)
            self.assertEqual((s["state"], rc), ("degraded", 1), sec)
            self.assertEqual(s["sections"]["contradictions"], 1)

    def test_not_applicable_section_is_legal(self):
        doc = good_doc()
        doc["deepseek_reserve"].update(
            ok=False, degraded=False, consistent=None,
            warning="账本未启用不适用")
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("ok", 0))

    def test_state_inconsistent_with_sections(self):
        doc = good_doc()
        doc["deepseek_dedup"].update(ok=False, degraded=True,
                                     consistent=None, warning="源坏")
        # 顶层仍报 ok/false/[] —— 与段汇总不一致
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("degraded", 1))
        self.assertTrue(any("不一致" in w for w in s["warnings"]))
        # 顶层如实 degraded 时同样 exit1（段 degraded 本身）
        doc.update(state="degraded", degraded=True, reasons=["dedup 源坏"])
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("degraded", 1))

    def test_consistent_false_is_degraded(self):
        doc = good_doc()
        doc["isolated_queue_plan"]["consistent"] = False
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("degraded", 1))
        self.assertEqual(s["sections"]["consistent_false"], 1)

    def test_local_path_and_fingerprint_leak(self):
        for leak in ("/home/someone/workspace/x.json",
                     "C:\\Users\\someone\\x",
                     "a" * 64,
                     "AUTO-some-task-1219"):
            doc = good_doc()
            doc["deepseek_freshness"]["warning"] = f"源在 {leak}"
            s, rc = self.run_doc(doc)
            self.assertEqual((s["state"], rc), ("degraded", 1), leak)
            self.assertTrue(any("剥离" in w for w in s["warnings"]))
            self.assertNotIn(leak, json.dumps(s, ensure_ascii=False))
        doc = good_doc()
        doc["isolated_queue_plan"]["ranked_top"] = [{"id": "x"}]
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("degraded", 1))
        # 计数键合法不误拦
        doc = good_doc()
        doc["isolated_queue_plan"]["ranked_top_count"] = 10
        doc["deepseek_dedup"]["duplicate_fingerprint_count"] = 0
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("ok", 0))

    def test_warnings_never_echo_original(self):
        # 刑部 conditional 必改：degraded 段 warning / schema / state
        # 含本机路径时，路径不得出现在 summary 任何位置。
        leak = "/home/someone/secret/x.json"
        doc = good_doc()
        doc["deepseek_dedup"].update(ok=False, degraded=True,
                                     consistent=None,
                                     warning=f"源在 {leak}")
        doc.update(state="degraded", degraded=True, reasons=["源坏"])
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("degraded", 1))
        self.assertNotIn(leak, json.dumps(s, ensure_ascii=False))
        self.assertTrue(any("deepseek_dedup" in w and "不回显" in w
                            for w in s["warnings"]))
        for field in ("schema", "state", "generatedAt"):
            doc = good_doc()
            doc[field] = leak
            s, rc = self.run_doc(doc)
            self.assertEqual((s["state"], rc), ("invalid", 2), field)
            self.assertNotIn(leak, json.dumps(s, ensure_ascii=False),
                             field)

    def test_leak_key_never_echoed_in_nested_where(self):
        # 刑部复核 conditional：泄漏样式作键、嵌套值再命中时，
        # where 拼接不得回显键原文（占位 <键已剥离> 代替）。
        path_key = "/home/someone/secret/x.json"
        auto_key = "AUTO-some-task-1219"
        forms = (
            # 路径键 + 嵌套泄漏值
            ({path_key: {"inner": "/tmp/evil"}}, (path_key, "/tmp/evil")),
            # AUTO-id 键 + 嵌套泄漏值
            ({auto_key: {"inner": "/tmp/evil"}}, (auto_key, "/tmp/evil")),
            # 路径键下嵌套未剥离键 sha256
            ({path_key: {"sha256": "x"}}, (path_key,)),
        )
        for extra, leaks in forms:
            doc = good_doc()
            doc["sources"].update(extra)
            s, rc = self.run_doc(doc)
            self.assertEqual((s["state"], rc), ("degraded", 1), extra)
            dumped = json.dumps(s, ensure_ascii=False)
            for leak in leaks:
                self.assertNotIn(leak, dumped, extra)
            self.assertTrue(any("<键已剥离>" in w
                                for w in s["warnings"]), extra)

    def test_colon_tight_path_leak_no_url_false_positive(self):
        # 非阻断观察：note:/home/x 冒号紧贴形命中；URL 不误拦。
        doc = good_doc()
        doc["deepseek_freshness"]["warning"] = "note:/home/someone/x"
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("degraded", 1))
        self.assertTrue(any("剥离" in w for w in s["warnings"]))
        self.assertNotIn("/home/someone",
                         json.dumps(s, ensure_ascii=False))
        doc = good_doc()
        doc["deepseek_freshness"]["warning"] = \
            "见 https://example.com/home/page 与 https://a/tmp/x"
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("ok", 0))

    def test_future_timestamp(self):
        doc = good_doc()
        doc["generatedAt"] = (NOW + timedelta(seconds=3600)).isoformat()
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("invalid", 2))
        # 容差内小未来不误报
        doc["generatedAt"] = (NOW + timedelta(seconds=30)).isoformat()
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("ok", 0))
        # 无时区不可信
        doc["generatedAt"] = "2026-12-19T15:00:00"
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("invalid", 2))

    def test_stale_and_degraded_both_reported(self):
        doc = good_doc()
        doc["generatedAt"] = (NOW - timedelta(seconds=999)).isoformat()
        doc["deepseek_dedup"].update(ok=False, degraded=True,
                                     consistent=None, warning="源坏")
        doc.update(state="degraded", degraded=True, reasons=["源坏"])
        s, rc = self.run_doc(doc)
        self.assertEqual((s["state"], rc), ("stale", 1))
        self.assertTrue(s["degraded"])
        self.assertGreaterEqual(len(s["warnings"]), 2)

    def test_cli_usage_and_json(self):
        script = str(Path(__file__).resolve().parent / "advisory_audit.py")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "advisory-live.json"
            p.write_text(json.dumps(good_doc()), encoding="utf-8")
            ok = subprocess.run(
                [sys.executable, script, "--file", str(p),
                 "--now", NOW.isoformat()],
                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(json.loads(ok.stdout)["state"], "ok")
            for argv in (["--now", "不是时间"], ["--max-age-sec", "0"],
                         ["--max-age-sec", "-5"],
                         ["--max-age-sec", "nan"],
                         ["--max-age-sec", "inf"],
                         ["--max-age-sec", "-inf"]):
                bad = subprocess.run(
                    [sys.executable, script, "--file", str(p), *argv],
                    capture_output=True, text=True)
                self.assertEqual(bad.returncode, 2, argv)

    def test_max_age_nonfinite_not_ok(self):
        # nan/inf 只判 <=0 会漏过把 stale 供给报 ok（假绿）：
        # audit() 直调非有限/非正/非数值一律 invalid exit2，
        # max_age_sec 回显 null 保 json 合法。
        doc = good_doc()
        doc["generatedAt"] = (NOW - timedelta(seconds=3600)).isoformat()
        for bad in (float("nan"), float("inf"), float("-inf"),
                    0, -5, True, "300", None):
            s, rc = self.run_doc(doc, max_age=bad)
            self.assertEqual((s["state"], rc), ("invalid", 2), bad)
            self.assertNotEqual(s["state"], "ok")
            self.assertIsNone(s["max_age_sec"])
            json.dumps(s, allow_nan=False)
        # 合法上限不回归：3600s 供给对 300s 上限仍 stale。
        s, rc = self.run_doc(doc, max_age=300)
        self.assertEqual((s["state"], rc), ("stale", 1))

    def test_doc_not_mutated(self):
        doc = good_doc()
        snapshot = copy.deepcopy(doc)
        self.run_doc(doc)
        self.assertEqual(doc, snapshot)


if __name__ == "__main__":
    unittest.main(verbosity=2)
