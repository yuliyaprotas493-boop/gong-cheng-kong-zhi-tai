#!/usr/bin/env python3
"""alarm_schedule.py 隔离测试：python3 scripts/test_alarm_schedule.py

全在临时目录跑（探针源/store/outbox/state/log/out 全指隔离区），
不碰生产告警区、不造假告警污染生产。覆盖：额度 critical 去重与
恢复自动关、停更桶不刷屏、源损坏告警且不关旧条、待注册跳过、
每日窗口/同日幂等、deliver 失败重试不重复追加汇总卡、新 critical
当次升级不冒充每日完成、state 损坏拒绝、routine eval 失败探针；
刑部审两条件：厂家 ok=false/无百分比不关旧条、升级投递失败
次轮重试既有卡不重复追加。
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "alarm_schedule.py"
T0 = "2026-12-19T08:00:00+08:00"   # 每日窗口 09:05 之前
T1 = "2026-12-19T09:10:00+08:00"   # 窗口后


class AlarmScheduleTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.data = self.root / "data"
        (self.data / "learning").mkdir(parents=True)
        self.store = self.root / "alarms.jsonl"
        self.outbox = self.root / "alarm-outbox.jsonl"
        self.state = self.root / "state.json"
        self.write_sources()

    def tearDown(self):
        self.td.cleanup()

    def write_json(self, name, doc):
        (self.data / name).write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def write_sources(self, glm_pct=44, at="2026-12-19T00:00:00+00:00"):
        self.write_json("quota-live.json", {
            "generatedAt": at, "stale": False,
            "pending": {"kimi": {}},
            "providers": [
                {"provider": "glm", "ok": True, "lanes": [
                    {"remain_pct": glm_pct}]},
                {"provider": "kimi", "ok": False, "lanes": []}]})
        self.write_json("health-live.json", {
            "at": at, "ok": True, "lines": {"collector": {"ok": True}}})
        self.write_json("freshness-live.json", {
            "at": at, "level": "ok",
            "checks": [{"name": "sessions", "level": "ok"}]})
        self.write_json("relay-status.json", {
            "at": at, "ledger_corrupt": False, "state_corrupt": False,
            "kill_switch_on": False, "unknown_ids": []})
        self.write_json("seat-bindings.json", {"generatedAt": at})
        self.write_json("tasks-live.json",
                        {"generatedAt": at, "state": "ok"})
        (self.data / "learning" / "routine-log.jsonl").write_text(
            json.dumps({"at": at, "caller": "watchdog-cron", "ok": True,
                        "eval_new_failures": [], "apply_errors": []}) + "\n",
            encoding="utf-8")

    def run_cli(self, cmd, now=T0, *extra):
        argv = [sys.executable, str(SCRIPT), cmd, "--now", now,
                "--data-dir", str(self.data), "--store", str(self.store),
                "--outbox", str(self.outbox), "--state", str(self.state),
                "--log", str(self.root / "log.jsonl"),
                "--out", str(self.root / "public"),
                "--out", str(self.root / "dist"), *extra]
        p = subprocess.run(argv, capture_output=True, text=True)
        out = json.loads(p.stdout) if p.stdout.strip().startswith("{") \
            else {}
        return p.returncode, out, p.stderr

    def records(self):
        if not self.store.exists():
            return []
        return [json.loads(l) for l in
                self.store.read_text(encoding="utf-8").splitlines() if l.strip()]

    def outbox_entries(self):
        if not self.outbox.exists():
            return []
        return [json.loads(l) for l in
                self.outbox.read_text(encoding="utf-8").splitlines()
                if l.strip()]

    def test_healthy_tick_no_alarm_pending_skipped(self):
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["probe"]["emitted"], [])
        # MiniMax编码4：health_summary advisory 附加字段真走 tick 输出，
        # 不改 emitted/exit 既有口径
        hs = out["probe"]["health_summary"]
        self.assertTrue(hs["ok"])
        self.assertTrue(hs["advisory_only"])
        self.assertEqual(hs["overall"], "ok")
        self.assertTrue(any("kimi" in n for n in out["probe"]["notes"]))
        self.assertEqual(self.records(), [])

    def test_quota_critical_dedup_and_recovery_auto_resolve(self):
        self.write_sources(glm_pct=0)
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        emitted = out["probe"]["emitted"]
        self.assertEqual([e["probe"] for e in emitted], ["glm-week-quota"])
        self.assertEqual(emitted[0]["severity"], "critical")
        self.assertFalse(emitted[0]["duplicate"])
        # 同读数再 tick：去重只更新 count，不建第二条
        self.write_sources(glm_pct=0, at="2026-12-19T00:15:00+00:00")
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertTrue(out["probe"]["emitted"][0]["duplicate"])
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.records()[0]["count"], 2)
        # 恢复：自动关旧条，留处置说明
        self.write_sources(glm_pct=80, at="2026-12-19T00:30:00+00:00")
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:30:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out["probe"]["auto_resolved"]), 1)
        rec = self.records()[0]
        self.assertEqual(rec["status"], "resolved")
        self.assertEqual(rec["resolved_by"], "alarm-schedule")

    def test_stale_bucket_no_spam_and_manual_alarm_untouched(self):
        # 人工告警（探针名不在注册表）永不自动关
        alarms = Path(__file__).resolve().parent / "learning_alarms.py"
        subprocess.run([sys.executable, str(alarms), "emit",
                        "--store", str(self.store), "--now", T0,
                        "--probe", "manual-probe", "--reading", "1",
                        "--threshold", "0", "--needs", "人工处置"],
                       check=True, capture_output=True, text=True)
        # health 停更（at 远旧于 now）：桶读数两轮同一指纹
        self.write_json("health-live.json", {
            "at": "2026-12-18T00:00:00+00:00", "ok": True,
            "lines": {"collector": {"ok": True}}})
        for now in (T0, "2026-12-19T08:15:00+08:00"):
            code, out, err = self.run_cli("probe-tick", now)
            self.assertEqual(code, 0, err)
        stale = [r for r in self.records()
                 if r["probe"] == "health-live-stale"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["count"], 2)
        manual = [r for r in self.records()
                  if r["probe"] == "manual-probe"][0]
        self.assertEqual(manual["status"], "open")

    def test_corrupt_source_alarms_and_keeps_old(self):
        self.write_sources(glm_pct=0)
        self.run_cli("probe-tick")
        (self.data / "quota-live.json").write_text("{坏", encoding="utf-8")
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out["probe"]["source_errors"]), 1)
        probes = {r["probe"]: r["status"] for r in self.records()}
        self.assertEqual(probes["quota-source"], "open")
        # 读不到≠恢复：旧额度告警不自动关
        self.assertEqual(probes["glm-week-quota"], "open")
        # 源恢复且额度恢复：两条都自动关
        self.write_sources(glm_pct=80, at="2026-12-19T00:30:00+00:00")
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:30:00+08:00")
        self.assertEqual(code, 0, err)
        probes = {r["probe"]: r["status"] for r in self.records()}
        self.assertEqual(probes["quota-source"], "resolved")
        self.assertEqual(probes["glm-week-quota"], "resolved")

    def test_routine_eval_failure_probe(self):
        (self.data / "learning" / "routine-log.jsonl").write_text(
            json.dumps({"at": "2026-12-19T00:00:00+00:00",
                        "caller": "watchdog-cron", "ok": False,
                        "eval_new_failures": ["case-1"],
                        "apply_errors": []}) + "\n", encoding="utf-8")
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        self.assertEqual([e["probe"] for e in out["probe"]["emitted"]],
                         ["learning-routine-eval"])
        self.assertEqual(self.records()[0]["recipient"], "libu-li")

    def test_daily_window_and_same_day_idempotent(self):
        code, out, err = self.run_cli("daily", T0)
        self.assertEqual(code, 0, err)
        self.assertFalse(out["daily"]["ran"])   # 窗口前不跑
        self.assertEqual(self.outbox_entries(), [])
        code, out, err = self.run_cli("daily", T1)
        self.assertEqual(code, 0, err)
        self.assertTrue(out["daily"]["ran"])
        entries = self.outbox_entries()
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["delivered"])
        # 同日重跑幂等跳过，不追加第二张卡
        code, out, err = self.run_cli(
            "daily", "2026-12-19T09:25:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertFalse(out["daily"]["ran"])
        self.assertEqual(len(self.outbox_entries()), 1)

    def test_deliver_failure_retry_no_duplicate_card(self):
        fake = self.root / "fake_publish.py"
        fake.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
        code, out, err = self.run_cli(
            "daily", T1, "--publish-web", str(fake))
        self.assertEqual(code, 1)               # 失败不假报
        entries = self.outbox_entries()
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]["delivered"])
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertNotIn("last_daily_date", state)   # 不标完成
        # 下一轮真 publish 重试：summary 同指纹不重复追加，deliver 成功
        code, out, err = self.run_cli(
            "daily", "2026-12-19T09:25:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertTrue(out["daily"]["summary_duplicate"])
        entries = self.outbox_entries()
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["delivered"])

    def test_new_critical_immediate_not_daily(self):
        self.write_sources(glm_pct=0)
        code, out, err = self.run_cli("tick", T0)   # 窗口外
        self.assertEqual(code, 0, err)
        self.assertTrue(out["daily"]["ran"])
        self.assertIn("当次升级", out["daily"]["reason"])
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertNotIn("last_daily_date", state)  # 不冒充每日完成
        self.assertEqual(len(self.outbox_entries()), 1)
        # 次轮同 critical 去重，不重复 summary 刷屏
        self.write_sources(glm_pct=0, at="2026-12-19T00:15:00+00:00")
        code, out, err = self.run_cli(
            "tick", "2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertFalse(out["daily"]["ran"])
        self.assertEqual(len(self.outbox_entries()), 1)

    def test_quota_unreadable_keeps_open_until_real_recovery(self):
        # 刑部审条件1：ok=false/无百分比是读不到，不是已恢复，
        # 不得自动关已有 critical；真读到 >10% 才关。
        self.write_sources(glm_pct=0)
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.records()[0]["status"], "open")
        for glm_row, now, at in (
                ({"provider": "glm", "ok": False, "lanes": []},
                 "2026-12-19T08:15:00+08:00", "2026-12-19T00:15:00+00:00"),
                ({"provider": "glm", "ok": True, "lanes": []},
                 "2026-12-19T08:30:00+08:00", "2026-12-19T00:30:00+00:00")):
            self.write_sources(at=at)
            self.write_json("quota-live.json", {
                "generatedAt": at, "stale": False, "pending": {},
                "providers": [glm_row]})
            code, out, err = self.run_cli("probe-tick", now)
            self.assertEqual(code, 0, err)
            self.assertEqual(out["probe"]["auto_resolved"], [])
            self.assertTrue(any("不关旧条" in n
                                for n in out["probe"]["notes"]))
            self.assertEqual(self.records()[0]["status"], "open")
        self.write_sources(glm_pct=80, at="2026-12-19T00:45:00+00:00")
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:45:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out["probe"]["auto_resolved"]), 1)
        self.assertEqual(self.records()[0]["status"], "resolved")

    def test_immediate_deliver_failure_retried_next_tick(self):
        # 刑部审条件2/变异B：窗口外新 critical 升级投递失败 exit1
        # 留 pending；次轮同 critical 已 duplicate，仍重试既有卡，
        # 成功且 outbox 仍一张卡、pending 清除。
        fake = self.root / "fake_publish.py"
        fake.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
        self.write_sources(glm_pct=0)
        code, out, err = self.run_cli(
            "tick", T0, "--publish-web", str(fake))
        self.assertEqual(code, 1)
        entries = self.outbox_entries()
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]["delivered"])
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["immediate_pending"]["outbox_id"],
                         entries[0]["id"])
        self.assertNotIn("last_daily_date", state)
        self.write_sources(glm_pct=0, at="2026-12-19T00:15:00+00:00")
        code, out, err = self.run_cli(
            "tick", "2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertTrue(out["daily"]["ran"])
        self.assertIn("重试投递", out["daily"]["reason"])
        self.assertEqual(out["daily"]["delivered_now"], 1)
        entries = self.outbox_entries()
        self.assertEqual(len(entries), 1)       # 不重复追加卡
        self.assertTrue(entries[0]["delivered"])
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertNotIn("immediate_pending", state)
        self.assertNotIn("last_daily_date", state)  # 不冒充每日完成

    def test_corrupt_state_rejected_not_overwritten(self):
        self.state.write_text("{坏", encoding="utf-8")
        code, out, err = self.run_cli("tick", T1)
        self.assertEqual(code, 1)
        self.assertEqual(self.state.read_text(encoding="utf-8"), "{坏")

    def test_routine_log_history_bad_and_u2028(self):
        # 审查修复3：routine 探针只读末行，历史坏行不毒化；末行内
        # 字面 U+2028 不拆行；非 UTF-8 收口 source 告警不抛栈
        routine = self.data / "learning" / "routine-log.jsonl"
        last = json.dumps({"at": "2026-12-19T00:00:00+00:00",
                           "caller": "watchdog-cron", "ok": True,
                           "eval_new_failures": [], "apply_errors": [],
                           "note": "甲\u2028乙"}, ensure_ascii=False)
        routine.write_text("{历史坏行\n" + last + "\n", encoding="utf-8")
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["probe"]["source_errors"], [])
        routine.write_bytes(b'{"a":"\xff"}\n')
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(out["probe"]["source_errors"]), 1)
        self.assertIn("UTF-8", str(out["probe"]["source_errors"]))

    def test_routine_log_history_non_utf8_not_poisoning(self):
        # 审查修复3返工条件1：历史非 UTF-8 行+末行完好探针正常
        # （原整文件 strict 解码每轮 SourceError 毒化）；末行非
        # UTF-8 仍 SourceError；尾随纯空白行（含 NBSP）跳过
        routine = self.data / "learning" / "routine-log.jsonl"
        last = json.dumps({"at": "2026-12-19T00:00:00+00:00",
                           "caller": "watchdog-cron", "ok": True,
                           "eval_new_failures": [], "apply_errors": []})
        routine.write_bytes(b'{"a":"\xff"}\n' + last.encode() + b"\n")
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["probe"]["source_errors"], [])
        routine.write_bytes(last.encode() + b"\n\xc2\xa0\n")
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["probe"]["source_errors"], [])
        routine.write_bytes(last.encode() + b'\n{"a":"\xff"}\n')
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(len(out["probe"]["source_errors"]), 1)
        self.assertIn("UTF-8", str(out["probe"]["source_errors"]))


    def test_quarantine_surfaces_in_tick_daily(self):
        # 审查修复4：store/outbox 形状坏行隔离不毒化 tick，
        # 明细浮到 probe/daily 结果不静默
        self.store.write_bytes(b"{store-bad\n")
        self.outbox.write_bytes(b"{outbox-bad\n")
        code, out, err = self.run_cli("tick", T0)
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [q["reason"] for q in out["probe"]["quarantined"]],
            ["bad_json"])
        self.assertFalse(out["daily"]["ran"])   # 窗口前
        self.assertEqual(
            [q["reason"] for q in out["daily"]["quarantined"]],
            ["bad_json"])
        self.assertTrue(
            (self.root / "alarms.jsonl.quarantine.jsonl").exists())
        self.assertTrue(
            (self.root / "alarm-outbox.jsonl.quarantine.jsonl").exists())
        self.assertEqual(self.records(), [])
        self.assertEqual(self.outbox_entries(), [])

    def test_pending_semantic_quarantined_tick_continues(self):
        # 审查修复5：每日卡落盘后篡改 markdown（指纹不符），次轮
        # tick pending 检查逐行隔离不毒化，计数明细浮到 daily，
        # tick 照常成功、坏卡不标 delivered。
        code, _out, err = self.run_cli("daily", T1)
        self.assertEqual(code, 0, err)
        entry = self.outbox_entries()[0]
        entry["markdown"] = "# 被改过的卡\n"
        entry["delivered"] = False
        entry["delivery_status"] = "not_delivered"
        raw = (json.dumps(entry, ensure_ascii=False) + "\n").encode()
        self.outbox.write_bytes(raw)
        # 探针源保鲜，避免新 critical 走 immediate summary 追加新卡
        self.write_sources(at="2026-12-19T01:20:00+00:00")
        code, out, err = self.run_cli(
            "tick", "2026-12-19T09:25:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertEqual(out["daily"]["quarantined_count"], 1)
        self.assertEqual(
            [q["reason"] for q in out["daily"]["quarantined"]],
            ["fingerprint_mismatch"])
        self.assertEqual(self.outbox_entries(), [],
                         "语义坏卡已隔离出主文件，未标 delivered")
        docs = [json.loads(l) for l in
                (self.root / "alarm-outbox.jsonl.quarantine.jsonl")
                .read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["reason"], "fingerprint_mismatch")

    def test_immediate_retry_only_semantic_bad_quarantine_residual(self):
        # 审查修复5返工条件1：immediate_pending 重试时 outbox 仅
        # 一条语义坏 critical，delivered_now=0/published=false/
        # quarantined=1——state 不写 last_immediate_delivered_at
        # 假标送达，pending 改 quarantine_pending 隔离残留明标，
        # tick log 带 quarantined_count，次轮仍可见残留不静默。
        bad = {"schema": "learning-alarm-outbox/v1",
               "id": "alarm-summary-badcritical1",
               "summary_fingerprint": "0" * 64,
               "kind": "alarm_summary", "created_at": T0,
               "delivery_status": "not_delivered", "delivered": False,
               "direct_to_user": True, "undisposed_count": 1,
               "markdown": "# critical 卡（指纹已被改）\n"}
        self.outbox.write_text(
            json.dumps(bad, ensure_ascii=False) + "\n", encoding="utf-8")
        self.state.write_text(json.dumps({
            "schema": "alarm-schedule-state/v1",
            "immediate_pending": {"at": T0, "outbox_id": bad["id"],
                                  "probes": ["quota-glm"]}},
            ensure_ascii=False), encoding="utf-8")
        code, out, err = self.run_cli("tick", T0)
        self.assertEqual(code, 0, err)
        self.assertEqual(out["daily"]["delivered_now"], 0)
        self.assertFalse(out["daily"]["published"])
        self.assertEqual(out["daily"]["quarantined_count"], 1)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertNotIn("last_immediate_delivered_at", state,
                         "全隔离未投递不得假标已立即送达")
        self.assertNotIn("immediate_pending", state)
        residual = state["quarantine_pending"]
        self.assertEqual(residual["quarantined_count"], 1)
        self.assertEqual(residual["reasons"], ["fingerprint_mismatch"])
        self.assertIn("隔离不算送达", residual["note"])
        self.assertEqual(out["quarantine_pending"], residual)
        self.assertEqual(self.outbox_entries(), [])
        log = [json.loads(l) for l in
               (self.root / "log.jsonl").read_text(
                   encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(log[-1]["quarantined_count"], 1)
        self.assertEqual(log[-1]["quarantine_pending_count"], 1)
        # 次轮 tick：daily 未跑也持续浮现隔离残留，不静默
        self.write_sources(at="2026-12-19T00:15:00+00:00")
        code, out, err = self.run_cli(
            "tick", "2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertFalse(out["daily"]["ran"])
        self.assertEqual(
            out["daily"]["quarantine_pending"]["quarantined_count"], 1)
        self.assertEqual(
            out["quarantine_pending"]["reasons"],
            ["fingerprint_mismatch"])
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertIn("quarantine_pending", state)
        self.assertNotIn("last_immediate_delivered_at", state)
        log = [json.loads(l) for l in
               (self.root / "log.jsonl").read_text(
                   encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(log[-1]["quarantined_count"], 0)
        self.assertEqual(log[-1]["quarantine_pending_count"], 1)

    def test_usage_error_exit2(self):
        code, out, err = self.run_cli("daily", T1, "--daily-at", "99:99")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
