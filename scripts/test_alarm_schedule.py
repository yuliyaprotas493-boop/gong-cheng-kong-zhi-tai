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
        # 与生产 backend/data 同深度：auto-backlog 探针按 data_dir
        # 相对推导仓库 receipts 目录（提速3倍-B）
        self.data = self.root / "backend" / "data"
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
        # 提速3倍-B：auto-backlog 探针源（空账本=上限内）
        self.write_json("commitments.json",
                        {"meta": {"version": 1}, "commitments": []})
        self.write_json("workers-live.json", {"workers": []})
        # 波6分片D：governance 探针源（patrol 刚跑、水位内=健康）
        from datetime import datetime
        (self.data / "archive").mkdir(exist_ok=True)
        (self.data / "archive" / ".governance-state.json").write_text(
            json.dumps({"last_patrol_at": datetime.fromisoformat(at)
                        .timestamp(),
                        "last_apply_at": datetime.fromisoformat(at)
                        .timestamp(), "alarms": []}),
            encoding="utf-8")
        # 波8分片A P0-3：ensure 尾行治理执行结果健康
        (self.data / "ensure-loops.jsonl").write_text(
            json.dumps({"mode": "ensure", "ok": True,
                        "governance": {"exit": 0, "applied": False,
                                       "alarms": []}}) + "\n",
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

    def test_governance_water_and_stale_probe(self):
        # 波6分片D：超水位+patrol停更报警，恢复自动关
        (self.data / "collector-watch.log").write_bytes(b"y" * 1_100_000)
        (self.data / "archive" / ".governance-state.json").unlink()
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        probes = sorted(e["probe"] for e in out["probe"]["emitted"])
        # 波9独审必改2: state缺失last_apply同报governance-error
        self.assertEqual(probes, ["governance-error",
                                  "governance-patrol-stale",
                                  "governance-water"], out)
        self.write_sources(at="2026-12-19T00:15:00+00:00")
        (self.data / "collector-watch.log").write_bytes(b"y" * 100)
        code, out, err = self.run_cli(
            "probe-tick", now="2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        open_probes = [r["probe"] for r in self.records()
                       if r["status"] == "open"]
        self.assertNotIn("governance-water", open_probes)
        self.assertNotIn("governance-patrol-stale", open_probes)
        self.assertNotIn("governance-error", open_probes)

    def test_governance_error_and_stopped_probe(self):
        # 波8分片A P0-3：governanceError 直发告警，恢复自动关；
        # 急停尾行抑制 patrol-stale
        (self.data / "ensure-loops.jsonl").write_text(
            json.dumps({"mode": "ensure", "ok": True,
                        "governanceError": "patrol timeout 120s"})
            + "\n", encoding="utf-8")
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        probes = [e["probe"] for e in out["probe"]["emitted"]]
        self.assertIn("governance-error", probes, out)
        # 急停 + 状态停更：不发 stale，error 恢复自动关
        (self.data / "archive" / ".governance-state.json").unlink()
        (self.data / "ensure-loops.jsonl").write_text(
            json.dumps({"mode": "ensure", "ok": True,
                        "governanceSkipped": True}) + "\n",
            encoding="utf-8")
        code, out, err = self.run_cli(
            "probe-tick", now="2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        probes = [e["probe"] for e in out["probe"]["emitted"]]
        self.assertNotIn("governance-patrol-stale", probes, out)
        open_probes = [r["probe"] for r in self.records()
                       if r["status"] == "open"]
        self.assertNotIn("governance-error", open_probes)
        # 复审边界：非 dict 尾行 / governance:null+mode=ensure
        # 须报 governance-error 不崩 tick、不掩盖
        for bad in ('[1,2]\n',
                    json.dumps({"mode": "ensure",
                                "governance": None}) + "\n",
                    json.dumps({"mode": "ensure", "governance":
                                {"exit": True}}) + "\n"):
            (self.data / "ensure-loops.jsonl").write_text(
                bad, encoding="utf-8")
            code, out, err = self.run_cli(
                "probe-tick", now="2026-12-19T08:30:00+08:00")
            self.assertEqual(code, 0, err)
            probes = [e["probe"] for e in out["probe"]["emitted"]]
            self.assertIn("governance-error", probes, (bad, out))

    def test_governance_apply_overdue_probe(self):
        # 波9 P1: patrol新鲜但last_apply超due+冷却+宽限未推进报警,
        # last_apply推进恢复自动关; 未到due不报
        from datetime import datetime
        t0 = datetime.fromisoformat(T0).timestamp()
        state_p = self.data / "archive" / ".governance-state.json"
        state_p.write_text(json.dumps(
            {"last_patrol_at": t0, "last_apply_at": t0 - 20 * 3600,
             "alarms": []}), encoding="utf-8")
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        self.assertNotIn("governance-apply-overdue",
                         [e["probe"] for e in out["probe"]["emitted"]], out)
        state_p.write_text(json.dumps(
            {"last_patrol_at": t0,
             "last_apply_at": t0 - 32 * 3600, "alarms": []}),
            encoding="utf-8")
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        self.assertIn("governance-apply-overdue",
                      [e["probe"] for e in out["probe"]["emitted"]], out)
        state_p.write_text(json.dumps(
            {"last_patrol_at": t0, "last_apply_at": t0,
             "alarms": []}), encoding="utf-8")
        code, out, err = self.run_cli(
            "probe-tick", now="2026-12-19T08:15:00+08:00")
        self.assertEqual(code, 0, err)
        open_probes = [r["probe"] for r in self.records()
                       if r["status"] == "open"]
        self.assertNotIn("governance-apply-overdue", open_probes)
        # 波9独审必改2：last_apply 缺失/NaN 不静默，报 governance-error
        for bad in (None, float("nan"), "脏串", 0):
            state_p.write_text(json.dumps(
                {"last_patrol_at": t0, "last_apply_at": bad,
                 "alarms": []}), encoding="utf-8")
            code, out, err = self.run_cli(
                "probe-tick", now="2026-12-19T08:30:00+08:00")
            self.assertEqual(code, 0, err)
            self.assertIn("governance-error",
                          [e["probe"] for e in out["probe"]["emitted"]],
                          (bad, out))
        # 波9独审必改1：backup incomplete 超cap 接告警面
        state_p.write_text(json.dumps(
            {"last_patrol_at": t0, "last_apply_at": t0, "alarms": [],
             "manifest_complete": False,
             "backup_incomplete_count": 6}), encoding="utf-8")
        code, out, err = self.run_cli(
            "probe-tick", now="2026-12-19T08:45:00+08:00")
        self.assertEqual(code, 0, err)
        self.assertIn("governance-backup-incomplete",
                      [e["probe"] for e in out["probe"]["emitted"]], out)
        # 单条件：count=3旧套+manifest complete不报；count超cap单独报
        for mc, cnt, expect in ((True, 3, False), (True, 6, True),
                                (False, 3, True)):
            state_p.write_text(json.dumps(
                {"last_patrol_at": t0, "last_apply_at": t0,
                 "alarms": [], "manifest_complete": mc,
                 "backup_incomplete_count": cnt}), encoding="utf-8")
            code, out, err = self.run_cli(
                "probe-tick", now="2026-12-19T09:00:00+08:00")
            self.assertEqual(code, 0, err)
            got = "governance-backup-incomplete" in \
                [e["probe"] for e in out["probe"]["emitted"]]
            self.assertEqual(got, expect, (mc, cnt, out))
        # bool时间戳不放行
        state_p.write_text(json.dumps(
            {"last_patrol_at": t0, "last_apply_at": True,
             "alarms": []}), encoding="utf-8")
        code, out, err = self.run_cli(
            "probe-tick", now="2026-12-19T09:15:00+08:00")
        self.assertIn("governance-error",
                      [e["probe"] for e in out["probe"]["emitted"]], out)
        # 急停抑制 backup-incomplete/apply错误
        (self.data / "ensure-loops.jsonl").write_text(
            json.dumps({"mode": "ensure", "ok": True,
                        "governanceSkipped": True}) + "\n",
            encoding="utf-8")
        state_p.write_text(json.dumps(
            {"last_patrol_at": t0, "last_apply_at": None,
             "alarms": [], "manifest_complete": False,
             "backup_incomplete_count": 9}), encoding="utf-8")
        code, out, err = self.run_cli(
            "probe-tick", now="2026-12-19T09:30:00+08:00")
        probes = [e["probe"] for e in out["probe"]["emitted"]]
        self.assertNotIn("governance-backup-incomplete", probes, out)
        self.assertNotIn("governance-apply-overdue", probes, out)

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

    def test_auto_resolve_cas_race_and_invalid_snapshot(self):
        # 指南落地34：list 快照后同指纹新失败（duplicate/reopen）
        # 不得被本轮恢复误关——CAS changed 跳过明标、下轮重试关成；
        # 快照字段畸形 fail-closed invalid 跳过；快照后已被他人关
        # already_resolved 跳过不冒充本轮关。进程内注入竞态，
        # store/data 全隔离。
        sys.path.insert(0, str(SCRIPT.parent))
        import alarm_schedule as sched
        import learning_alarms as la
        from types import SimpleNamespace
        at = la.parse_time("2026-12-19T08:30:00+08:00", "at")

        def emit_glm(store, now):
            return la.cmd_emit(SimpleNamespace(
                store=str(store), now=now, data=None,
                probe="glm-week-quota", reading="0", threshold="10",
                category="quota", severity="critical",
                auto_handled=None, needs="户部核 glm 额度",
                next_daily_summary=None, overdue_hours=None,
                unfixable=False, needs_decision=False, immediate=True,
                recipient_vacant=False, vacant_seats=[]))["alarm"]

        def tick(store, inject=None):
            args = SimpleNamespace(store=str(store),
                                   data_dir=str(self.data),
                                   vacant_seats=[])
            if inject is None:
                return sched.run_probe_tick(args, at)
            real_list, done = la.cmd_list, {"v": False}

            def racing(ns):
                out = real_list(ns)
                if not done["v"]:
                    done["v"] = True
                    inject(out)
                return out
            la.cmd_list = racing
            try:
                return sched.run_probe_tick(args, at)
            finally:
                la.cmd_list = real_list

        def rec_of(store):
            return [json.loads(l) for l in
                    Path(store).read_text(encoding="utf-8")
                    .splitlines() if l.strip()][0]

        for shape in ("duplicate", "reopen", "already", "both",
                      "invalid"):
            store = self.root / f"cas-{shape}.jsonl"
            first = emit_glm(store, T0)

            def inject(out, shape=shape, store=store, first=first):
                if shape == "duplicate":
                    emit_glm(store, "2026-12-19T08:29:00+08:00")
                elif shape == "reopen":
                    la.cmd_resolve(SimpleNamespace(
                        store=str(store),
                        now="2026-12-19T08:28:00+08:00",
                        id=first["id"], by="other",
                        resolution="他人已处置"))
                    emit_glm(store, "2026-12-19T08:29:00+08:00")
                elif shape == "already":
                    la.cmd_resolve(SimpleNamespace(
                        store=str(store),
                        now="2026-12-19T08:28:00+08:00",
                        id=first["id"], by="other",
                        resolution="他人已处置"))
                elif shape == "both":
                    # 指南39 双真：duplicate 改 count 后他人关闭，
                    # CAS 比对不符且现已 resolved
                    emit_glm(store, "2026-12-19T08:29:00+08:00")
                    la.cmd_resolve(SimpleNamespace(
                        store=str(store),
                        now="2026-12-19T08:29:30+08:00",
                        id=first["id"], by="other",
                        resolution="他人已处置"))
                else:  # invalid：快照 count 畸形（布尔）
                    for a in out["alarms"]:
                        if a["id"] == first["id"]:
                            a["count"] = True

            out = tick(store, inject)
            self.assertEqual(out["auto_resolved"], [], shape)
            skipped = out["auto_resolve_skipped"]
            self.assertEqual(len(skipped), 1, shape)
            self.assertEqual(skipped[0]["id"], first["id"], shape)
            rec = rec_of(store)
            if shape == "duplicate":
                self.assertEqual(skipped[0]["skipped"], "changed")
                # 指南39：changed=CAS 比对不符消歧字段+文案
                self.assertEqual(
                    (skipped[0]["cas_mismatch"],
                     skipped[0]["already_resolved"]), (True, False))
                self.assertIn("CAS 比对不符", skipped[0]["reason"])
                self.assertIn("未关闭", skipped[0]["reason"])
                self.assertEqual((rec["status"], rec["count"]),
                                 ("open", 2))
            elif shape == "reopen":
                self.assertEqual(skipped[0]["skipped"], "changed")
                self.assertEqual(
                    (skipped[0]["cas_mismatch"],
                     skipped[0]["already_resolved"]), (True, False))
                self.assertEqual((rec["status"], rec["reopen_count"]),
                                 ("open", 1))
            elif shape == "already":
                self.assertEqual(skipped[0]["skipped"],
                                 "already_resolved")
                self.assertEqual(
                    (skipped[0]["cas_mismatch"],
                     skipped[0]["already_resolved"]), (False, True))
                self.assertEqual(rec["resolved_by"], "other")
            elif shape == "both":
                # 双真不被 changed 吞：已关闭非本轮关、不误称
                # 未关闭/下轮重试、不计 auto_resolved（上已断言）
                self.assertEqual(skipped[0]["skipped"],
                                 "changed_already_resolved")
                self.assertEqual(
                    (skipped[0]["cas_mismatch"],
                     skipped[0]["already_resolved"]), (True, True))
                self.assertIn("已关闭", skipped[0]["reason"])
                self.assertIn("非本轮", skipped[0]["reason"])
                self.assertNotIn("未关闭", skipped[0]["reason"])
                self.assertNotIn("下轮", skipped[0]["reason"])
                self.assertEqual((rec["status"], rec["resolved_by"]),
                                 ("resolved", "other"))
            else:
                self.assertEqual(skipped[0]["skipped"], "invalid")
                self.assertEqual(rec["status"], "open")
            if shape in ("duplicate", "reopen"):
                # 下轮新快照重试：正常关、无跳过字段（形状不变）
                out = tick(store)
                self.assertEqual(len(out["auto_resolved"]), 1, shape)
                self.assertNotIn("auto_resolve_skipped", out, shape)
                rec = rec_of(store)
                self.assertEqual(rec["status"], "resolved", shape)
                self.assertEqual(rec["resolved_by"], "alarm-schedule",
                                 shape)

    def test_invalid_snapshot_escalation_alarm(self):
        # 指南落地37：invalid 快照跳过须自动升级告警——首发
        # critical 进 new_critical、持续 invalid 同指纹去重只
        # 更新 count 不重复升级、invalid 消失后升级条随旧条
        # 一并自动关。进程内注入畸形快照，store/data 全隔离。
        sys.path.insert(0, str(SCRIPT.parent))
        import alarm_schedule as sched
        import learning_alarms as la
        from types import SimpleNamespace
        at = la.parse_time("2026-12-19T08:30:00+08:00", "at")
        store = self.root / "invalid-esc.jsonl"
        first = la.cmd_emit(SimpleNamespace(
            store=str(store), now=T0, data=None,
            probe="glm-week-quota", reading="0", threshold="10",
            category="quota", severity="critical", auto_handled=None,
            needs="户部核 glm 额度", next_daily_summary=None,
            overdue_hours=None, unfixable=False, needs_decision=False,
            immediate=True, recipient_vacant=False,
            vacant_seats=[]))["alarm"]

        def tick(invalid=False):
            args = SimpleNamespace(store=str(store),
                                   data_dir=str(self.data),
                                   vacant_seats=[])
            if not invalid:
                return sched.run_probe_tick(args, at)
            real_list, done = la.cmd_list, {"v": False}

            def racing(ns):
                out = real_list(ns)
                if not done["v"]:
                    done["v"] = True
                    for a in out["alarms"]:
                        if a["id"] == first["id"]:
                            a["count"] = True
                return out
            la.cmd_list = racing
            try:
                return sched.run_probe_tick(args, at)
            finally:
                la.cmd_list = real_list

        def recs():
            return [json.loads(l) for l in
                    store.read_text(encoding="utf-8").splitlines()
                    if l.strip()]

        out = tick(invalid=True)
        self.assertEqual(out["auto_resolve_skipped"][0]["skipped"],
                         "invalid")
        esc = [r for r in recs()
               if r["probe"] == "alarm-schedule-invalid-snapshot"]
        self.assertEqual(len(esc), 1)
        self.assertEqual((esc[0]["status"], esc[0]["severity"],
                          esc[0]["count"]), ("open", "critical", 1))
        self.assertIn("alarm-schedule-invalid-snapshot",
                      [e["probe"] for e in out["new_critical"]])
        # 持续 invalid：去重 count=2、不再进 new_critical、不刷屏
        out = tick(invalid=True)
        esc = [r for r in recs()
               if r["probe"] == "alarm-schedule-invalid-snapshot"]
        self.assertEqual((len(esc), esc[0]["count"],
                          esc[0]["status"]), (1, 2, "open"))
        self.assertNotIn("alarm-schedule-invalid-snapshot",
                         [e["probe"] for e in out["new_critical"]])
        # invalid 消失（真快照合格）：旧条与升级条一并自动关
        out = tick()
        self.assertNotIn("auto_resolve_skipped", out)
        by_probe = {r["probe"]: r for r in recs()}
        self.assertEqual(by_probe["glm-week-quota"]["status"],
                         "resolved")
        self.assertEqual(
            by_probe["alarm-schedule-invalid-snapshot"]["status"],
            "resolved")
        self.assertEqual(
            by_probe["alarm-schedule-invalid-snapshot"]
            ["resolved_by"], "alarm-schedule")

    def test_invalid_escalation_malformed_meta_alarm(self):
        # 指南落地40：升级条自身快照畸形（count 字符串/reopen
        # 字符串）须发二级 meta 升级——首发进 new_critical、持续
        # 去重不重复投递、invalid 并存不崩不 emit 原条、修复后
        # meta+升级条一并关、meta 自身畸形只 skipped 明标不三级。
        # 真 store 落盘畸形（非快照注入），store/data 全隔离。
        sys.path.insert(0, str(SCRIPT.parent))
        import alarm_schedule as sched
        import learning_alarms as la
        from types import SimpleNamespace
        at = la.parse_time("2026-12-19T08:05:00+08:00", "at")
        esc_probe = "alarm-schedule-invalid-snapshot"
        meta_probe = "alarm-schedule-invalid-snapshot-meta"

        def emit(store, probe, reading):
            return la.cmd_emit(SimpleNamespace(
                store=str(store), now=T0, data=None, probe=probe,
                reading=reading, threshold="invalid=0",
                category="other", severity="critical",
                auto_handled=None, needs="核畸形",
                next_daily_summary=None, overdue_hours=None,
                unfixable=False, needs_decision=False, immediate=True,
                recipient_vacant=False, vacant_seats=[]))["alarm"]

        def corrupt(store, probe, **kw):
            rows = [json.loads(l) for l in
                    Path(store).read_text(encoding="utf-8")
                    .splitlines() if l.strip()]
            for r in rows:
                if r["probe"] == probe:
                    r.update(kw)
            Path(store).write_text(
                "".join(json.dumps(r, ensure_ascii=False) + "\n"
                        for r in rows), encoding="utf-8")

        def tick(store):
            return sched.run_probe_tick(SimpleNamespace(
                store=str(store), data_dir=str(self.data),
                vacant_seats=[]), at)

        def recs(store):
            return [json.loads(l) for l in
                    Path(store).read_text(encoding="utf-8")
                    .splitlines() if l.strip()]

        # 升级条 count 字符串、invalid 已消失：meta 首发浮现
        store = self.root / "meta1.jsonl"
        emit(store, esc_probe, "invalid-snapshot")
        corrupt(store, esc_probe, count="bad-count")
        out = tick(store)
        meta = [r for r in recs(store) if r["probe"] == meta_probe]
        self.assertEqual((len(meta), meta[0]["status"],
                          meta[0]["severity"], meta[0]["reading"]),
                         (1, "open", "critical",
                          "invalid-snapshot-meta"))
        self.assertIn(meta_probe,
                      [e["probe"] for e in out["new_critical"]])
        self.assertEqual(
            [s["probe"] for s in out["auto_resolve_skipped"]],
            [esc_probe])
        self.assertNotIn("bad-count",
                         json.dumps(out, ensure_ascii=False))
        # 持续畸形：meta 去重 count=2、不重复进 new_critical
        out = tick(store)
        meta = [r for r in recs(store) if r["probe"] == meta_probe]
        self.assertEqual((len(meta), meta[0]["count"]), (1, 2))
        self.assertNotIn(meta_probe,
                         [e["probe"] for e in out["new_critical"]])
        # 修复升级条：meta+升级条一并自动关、无跳过字段
        corrupt(store, esc_probe, count=1)
        out = tick(store)
        self.assertNotIn("auto_resolve_skipped", out)
        by_probe = {r["probe"]: r for r in recs(store)}
        self.assertEqual(by_probe[esc_probe]["status"], "resolved")
        self.assertEqual(by_probe[meta_probe]["status"], "resolved")
        self.assertEqual(by_probe[meta_probe]["resolved_by"],
                         "alarm-schedule")
        # invalid + 升级条 reopen 字符串并存：发 meta 不崩、
        # 原升级条未被 duplicate 更新、两条 skipped 明标
        store = self.root / "meta2.jsonl"
        emit(store, "glm-week-quota", "0")
        corrupt(store, "glm-week-quota", count=True)
        emit(store, esc_probe, "invalid-snapshot")
        corrupt(store, esc_probe, reopen_count="bad")
        out = tick(store)
        rows = recs(store)
        self.assertTrue(any(r["probe"] == meta_probe
                            and r["status"] == "open" for r in rows))
        self.assertEqual([r for r in rows
                          if r["probe"] == esc_probe][0]["count"], 1)
        self.assertEqual(
            sorted(s["probe"] for s in out["auto_resolve_skipped"]),
            sorted([esc_probe, "glm-week-quota"]))
        # meta 自身畸形单独存在：skipped invalid 明标、不三级
        store = self.root / "meta3.jsonl"
        emit(store, meta_probe, "invalid-snapshot-meta")
        corrupt(store, meta_probe, count=0)
        out = tick(store)
        self.assertEqual(
            [s["probe"] for s in out["auto_resolve_skipped"]],
            [meta_probe])
        self.assertEqual(len(recs(store)), 1)
        self.assertEqual(out["new_critical"], [])

    def test_auto_backlog_cap_alarm_dedup_and_recovery(self):
        # 提速3倍-B：AUTO 阻塞 25 > 上限 24 报警、去重、恢复自动关
        items = [{"id": f"AUTO-x{i}", "负责席": "工部一席",
                  "审查席": "刑部", "状态": "阻塞",
                  "登记id": f"x{i}", "下一动作": "待审"}
                 for i in range(25)]
        self.write_json("commitments.json",
                        {"meta": {"version": 2}, "commitments": items})
        self.write_json("workers-live.json", {"workers": [
            {"id": f"x{i}", "finishedAt": "2026-12-19T07:00:00+08:00"}
            for i in range(25)]})
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        emitted = [e for e in out["probe"]["emitted"]
                   if e["probe"] == "auto-backlog-cap"]
        self.assertEqual(len(emitted), 1)
        self.assertFalse(emitted[0]["duplicate"])
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:15:00+08:00")
        emitted = [e for e in out["probe"]["emitted"]
                   if e["probe"] == "auto-backlog-cap"]
        self.assertTrue(emitted[0]["duplicate"])
        # 恢复到上限内：自动关旧条
        self.write_json("commitments.json",
                        {"meta": {"version": 3}, "commitments": []})
        code, out, err = self.run_cli(
            "probe-tick", "2026-12-19T08:30:00+08:00")
        self.assertEqual(code, 0, err)
        recs = [r for r in self.records()
                if r["probe"] == "auto-backlog-cap"]
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["status"], "resolved")

    def test_bad_receipts_cap_alarm(self):
        # 坏回执上限 0：receipts 目录一个不可解析 .json 即报警
        receipts = self.root / "receipts"
        receipts.mkdir()
        (receipts / "bad.json").write_text("not json", encoding="utf-8")
        code, out, err = self.run_cli("probe-tick")
        self.assertEqual(code, 0, err)
        emitted = [e for e in out["probe"]["emitted"]
                   if e["probe"] == "bad-receipts-cap"]
        self.assertEqual(len(emitted), 1)

    def test_usage_error_exit2(self):
        code, out, err = self.run_cli("daily", T1, "--daily-at", "99:99")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
