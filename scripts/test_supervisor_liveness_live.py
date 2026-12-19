#!/usr/bin/env python3
"""supervisor_liveness_live 生成器单测（免费池11+返工条件2）：
正常/空成员/源坏 degraded 不假 0/display 异常/SystemExit/脱敏
blob（完整 worker/batch id、证据路径目录段不入供给）/真判定接线。"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import supervisor_liveness_live as sll  # noqa: E402

NOW = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)


def write_sources(data, commitments=None, batches=None, workers=None):
    (data / "commitments.json").write_text(json.dumps({
        "commitments": commitments or [], "batches": batches or [],
    }), encoding="utf-8")
    (data / "workers-live.json").write_text(json.dumps({
        "workers": workers or [],
    }), encoding="utf-8")


class SupervisorLivenessLiveTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.data = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_empty_batches_ok_true_zero(self):
        write_sources(self.data)
        doc = sll.collect(NOW, self.data)
        self.assertEqual(doc["schema"], "supervisor-liveness-live/v1")
        self.assertEqual(doc["state"], "ok")
        self.assertEqual(doc["members"], [])
        self.assertEqual(doc["counts"], {"members": 0,
                                         "suspected_stuck": 0,
                                         "ok": 0, "unknown": 0})

    def test_missing_source_degraded_counts_null_not_zero(self):
        doc = sll.collect(NOW, self.data)
        self.assertEqual(doc["state"], "degraded")
        self.assertEqual(doc["members"], [])
        self.assertTrue(all(v is None for v in doc["counts"].values()))
        self.assertTrue(doc["reasons"])

    def test_bad_shape_degraded(self):
        (self.data / "commitments.json").write_text("[]")
        (self.data / "workers-live.json").write_text(
            json.dumps({"workers": []}))
        doc = sll.collect(NOW, self.data)
        self.assertEqual(doc["state"], "degraded")
        self.assertIsNone(doc["counts"]["suspected_stuck"])

    def test_real_assess_and_display_stuck(self):
        # 刑部条件2探针形：完整 worker id 经 last_action_source、
        # batch_id、notes 相对证据路径原样入供给——返工后全剥。
        old = (NOW - timedelta(hours=3)).isoformat()
        write_sources(
            self.data,
            commitments=[{"id": "member-12345678",
                          "登记id": "worker-secret-9999",
                          "负责席": "工部一席", "状态": "在跑",
                          "证据路径": "workspace/frontend-20261218/"
                                      "secret-evidence.md",
                          "更新时间": old}],
            batches=[{"batch_id": "BATCH-SECRET-1", "状态": "进行中",
                      "成员承诺ids": ["member-12345678"]}],
            workers=[{"id": "worker-secret-9999", "fn": "工部",
                      "startedAt": old,
                      "heartbeatAt": NOW.isoformat()}])
        doc = sll.collect(NOW, self.data)
        self.assertEqual(doc["state"], "ok")
        self.assertEqual(doc["counts"]["suspected_stuck"], 1)
        m = doc["members"][0]
        self.assertEqual(m["verdict"], "suspected_stuck")
        self.assertEqual(m["display"]["member_id_masked"],
                         "memb***5678")
        self.assertEqual(m["display"]["quiet_text"], "3h00m00s")
        self.assertGreater(
            m["display"]["quiet_over_threshold_multiple"], 1)
        self.assertIsNone(m["batch_id"])
        self.assertIn("work***9999", m["last_action_source"])
        blob = json.dumps(doc, ensure_ascii=False)
        for secret in ("member-12345678", "worker-secret-9999",
                       "BATCH-SECRET-1", "frontend-20261218",
                       "secret-evidence", "heartbeat"):
            self.assertNotIn(secret, blob)
        self.assertIn("memb***5678", blob)  # 脱敏 id 仍在

    def test_scrub_paths_and_ids_all_surfaces(self):
        # 全量自查：notes/source/reasons/fn/display 各面同收口——
        # /private/ 段相对路径、含空格证据路径、短 id、未知 worker
        # id、引号错误路径、Windows 路径、中文枚举不误伤。
        write_sources(self.data)
        row = {"member_id": "member-12345678",
               "worker_ids": ["w-short", "worker-secret-9999"],
               "batch_id": "BATCH-SECRET-1", "fn": "工部",
               "verdict": "suspected_stuck", "applicable": True,
               "last_action": NOW.isoformat(),
               "last_action_source":
                   "证据文件 mtime（workspace/private/含 空格/证据.md）",
               "quiet_sec": 9999, "threshold_sec": 1800,
               "baseline": "insufficient", "baseline_samples": 0,
               "evidence_missing": True,
               "notes": [
                   "证据文件不存在或不可 stat：workspace/private/"
                   "含 空格/secret.md（不免检，按其余实际动作判）",
                   "未来时刻：workers startedAt（worker-unknown-7777）"
                   "=x、w-short 与 member-12345678 与 BATCH-SECRET-1",
                   "三类实际动作证据全缺失/不可解析/在未来，判 unknown",
                   "错误 'backend/data/commitments.json' 与 "
                   "C:\\Users\\someone\\secret.md",
               ]}

        def assess(doc, by_id, now):
            return [row]

        def display(r):
            return {"member_id_masked": "memb***5678",
                    "quiet_text": "x", "threshold_text": "y",
                    "quiet_of_threshold_text": "z",
                    "quiet_of_threshold_percent": 100,
                    "quiet_over_threshold_multiple": 5.0,
                    "threshold_clamped_sec": 1800,
                    "extra": "worker-secret-9999 在 display 里"}

        doc = sll.collect(NOW, self.data, assess_fn=assess,
                          display_fn=display)
        blob = json.dumps(doc, ensure_ascii=False)
        for secret in ("member-12345678", "worker-secret-9999",
                       "worker-unknown-7777", "BATCH-SECRET-1",
                       "w-short", "private", "secret.md",
                       "commitments.json", "someone"):
            self.assertNotIn(secret, blob)
        self.assertIn("[path]", blob)
        self.assertIn("全缺失/不可解析/在未来", blob)  # 枚举不误伤
        self.assertIn("memb***5678", blob)

    def test_display_error_degraded_verdict_kept(self):
        write_sources(self.data)

        def assess(doc, by_id, now):
            return [{"member_id": "M1", "batch_id": "B1", "fn": "工部",
                     "verdict": "unknown", "applicable": True,
                     "last_action": None, "last_action_source": None,
                     "quiet_sec": None, "threshold_sec": 1800,
                     "baseline": "insufficient", "baseline_samples": 0,
                     "evidence_missing": True, "notes": []}]

        def boom(row):
            raise SystemExit(3)

        doc = sll.collect(NOW, self.data, assess_fn=assess,
                          display_fn=boom)
        self.assertEqual(doc["state"], "degraded")
        self.assertEqual(doc["members"][0]["verdict"], "unknown")
        self.assertEqual(doc["members"][0]["display"],
                         {"display_error": "SystemExit"})
        self.assertEqual(doc["counts"]["unknown"], 1)

    def test_main_exit_codes(self):
        out = self.data / "supervisor-liveness-live.json"
        self.assertEqual(
            sll.main(["--data-dir", str(self.data),
                      "--now", NOW.isoformat()]), 1)  # 源缺 degraded
        self.assertTrue(out.exists())
        write_sources(self.data)
        self.assertEqual(
            sll.main(["--data-dir", str(self.data),
                      "--now", NOW.isoformat()]), 0)
        self.assertEqual(
            sll.main(["--data-dir", str(self.data),
                      "--now", "垃圾"]), 2)


if __name__ == "__main__":
    unittest.main()
