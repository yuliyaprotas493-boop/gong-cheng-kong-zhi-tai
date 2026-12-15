#!/usr/bin/env python3
"""2026-12-15 低风险借鉴项测试: watchdog 状态机 / 快照 seq 防过期 / ccusage 估算账。
全在临时目录跑, 不碰现行 live 数据 (watchdog 待我定文件路径打补丁到 tmp)。
用法: python3 -m unittest test_lowrisk_upgrade -v
"""
import json, sys, tempfile, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import acp_probe, cost_ccusage, snapshot_guard, watchdog  # noqa: E402


class SnapshotGuardTest(unittest.TestCase):
    def test_seq_monotonic_and_stamp_fields(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            a = snapshot_guard.stamp({}, "watchdog-status", base)
            b = snapshot_guard.stamp({}, "watchdog-status", base)
            self.assertGreater(b["seq"], a["seq"])
            for k in ("seq", "generated_at", "collector_heartbeat_at"):
                self.assertIn(k, a)
            # 状态文件丢了 seq 也不回退 (epoch 微秒种子)
            (base / "snapshot-seq.json").unlink()
            c = snapshot_guard.stamp({}, "watchdog-status", base)
            self.assertGreater(c["seq"], b["seq"])
            # 不同流互不影响单调性
            d = snapshot_guard.stamp({}, "cost-live", base)
            self.assertGreater(d["seq"], 0)

    def test_stale_seq_rejected_by_gate(self):
        gate = snapshot_guard.SnapshotGate()
        ok, _ = gate.offer("s", {"seq": 100, "generated_at": "2026-12-15T00:00:10Z",
                                 "collector_heartbeat_at": "2026-12-15T00:00:10Z"})
        self.assertTrue(ok)
        ok, reason = gate.offer("s", {"seq": 99, "generated_at": "2026-12-15T00:00:09Z"})
        self.assertFalse(ok)                       # 旧 seq 拒收
        self.assertIn("stale-seq", reason)
        ok, _ = gate.offer("s", {"seq": 100})      # 同 seq 重放也拒
        self.assertFalse(ok)
        ok, reason = gate.offer("s", {"generatedAt": "x"})  # 接受过 seq 后无 seq 拒
        self.assertFalse(ok)
        self.assertEqual(gate.current("s")["seq"], 100)     # 没被旧包顶掉
        ok, _ = gate.offer("s", {"seq": 101, "generated_at": "2026-12-15T00:00:11Z"})
        self.assertTrue(ok)

    def test_heartbeat_stale_and_generated_backwards(self):
        now = time.time()
        old_hb = snapshot_guard.now_iso(now - 3600)
        ok, reason = snapshot_guard.validate_snapshot(
            {"seq": 5, "generated_at": snapshot_guard.now_iso(now),
             "collector_heartbeat_at": old_hb},
            {"seq": 4}, max_heartbeat_age_sec=300, now=now)
        self.assertFalse(ok)                       # 心跳停了装活 -> 拒
        self.assertIn("heartbeat-stale", reason)
        ok, reason = snapshot_guard.validate_snapshot(
            {"seq": 6, "generated_at": "2026-12-15T00:00:00Z"},
            {"seq": 5, "generated_at": "2026-12-15T01:00:00Z"})
        self.assertFalse(ok)
        self.assertIn("backwards", reason)
        # 旧格式首包兼容接受
        ok, _ = snapshot_guard.validate_snapshot({"generatedAt": "x"}, None)
        self.assertTrue(ok)


class WatchdogStateMachineTest(unittest.TestCase):
    def test_backoff_increments_and_fatal_budget(self):
        st = watchdog.new_line_state()
        now = 1_000_000.0
        expect = [30, 60, 120, 240, 480]
        for i, backoff in enumerate(expect, 1):
            state = watchdog.apply_heal(st, False, "boom", sec=1, now=now)
            self.assertEqual(st["fails"], i)
            self.assertEqual(st["backoffSec"], backoff)
            self.assertEqual(st["nextRetryAt"], now + backoff)
            if i < watchdog.MAX_RESTARTS:
                self.assertEqual(state, "BACKOFF")
        self.assertEqual(st["state"], "FATAL")     # 预算 5 次耗尽
        self.assertIsNotNone(st["fatalAt"])
        # FATAL 时检查仍异常: 状态保持 FATAL (cycle 据此不再自动拉起)
        watchdog.apply_check(st, False, now=now + 99999)
        self.assertEqual(st["state"], "FATAL")
        # 外部修好检查转 ok: 自动回 RUNNING 清零
        recovered = watchdog.apply_check(st, True, heartbeat_at="t", now=now + 99999)
        self.assertTrue(recovered)
        self.assertEqual((st["state"], st["fails"], st["fatalAt"]), ("RUNNING", 0, None))
        self.assertEqual(st["heartbeatAt"], "t")

    def test_heal_success_resets(self):
        st = watchdog.new_line_state()
        watchdog.apply_heal(st, False, "x", now=0)
        watchdog.apply_heal(st, False, "x", now=0)
        self.assertEqual(watchdog.apply_heal(st, True, now=0), "RUNNING")
        self.assertEqual(st["fails"], 0)
        self.assertEqual(watchdog.backoff_for(99), 600)  # 封顶

    def test_pending_decisions_add_resolve_dedupe(self):
        with tempfile.TemporaryDirectory() as td:
            orig = watchdog.PENDING_FILE
            watchdog.PENDING_FILE = Path(td) / "pending-decisions.json"
            try:
                st = watchdog.new_line_state()
                st.update(state="FATAL", fails=5, fatalAt="2026-12-15T00:00:00Z",
                          lastError="boom")
                watchdog.pending_add_fatal("quota", st)
                watchdog.pending_add_fatal("quota", st)  # 同 fatalAt 不重复写
                items = watchdog._pending_items()
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["status"], "pending")
                self.assertIn("--reset-line quota", items[0]["detail"])
                watchdog.pending_resolve_fatal("quota", "manual-reset-line")
                items = watchdog._pending_items()
                self.assertEqual(items[0]["status"], "resolved")
            finally:
                watchdog.PENDING_FILE = orig

    def test_check_heartbeat_fields(self):
        h = watchdog.check()  # 只读现行文件, 不自愈
        for line in ("collector", "quota", "orca", "cost", "context"):
            self.assertIn("heartbeatAt", h[line], line)
            self.assertIn("heartbeatAgeSec", h[line], line)
        self.assertIn("fakeAlive", h["collector"])
        self.assertIn("processAlive", h["collector"])


CCUSAGE_FIXTURE = {"daily": [
    {"period": "2026-12-14", "agent": "all",
     "metadata": {"agents": ["codex"]},
     "modelBreakdowns": [
         {"modelName": "gpt-x", "inputTokens": 1000, "outputTokens": 100,
          "cacheReadTokens": 5000, "cacheCreationTokens": 10, "cost": 0.25}]},
    {"period": "2026-12-15", "agent": "all",
     "agentBreakdowns": [
         {"agent": "claude", "modelBreakdowns": [
             {"modelName": "claude-sonnet-5", "inputTokens": 2000,
              "outputTokens": 200, "cacheReadTokens": 0,
              "cacheCreationTokens": 0, "cost": 0.5}]}]}]}


class CcusageLedgerTest(unittest.TestCase):
    def test_rows_shape_and_ingest_idempotent(self):
        rows = cost_ccusage.rows_from_ccusage(CCUSAGE_FIXTURE, "2026-12-15T04:00:00Z")
        self.assertEqual(len(rows), 2)
        r = rows[0]
        self.assertEqual(r["cost_source"], "price_map_estimate")
        self.assertEqual(r["member"], "codex")
        self.assertEqual(r["tokens"]["cacheRead"], 5000)
        self.assertEqual(r["tokens"]["total"], 6110)
        self.assertFalse(r["countInTotals"])       # 不与 token 真账双计
        self.assertEqual(rows[1]["member"], "claude")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            r1 = cost_ccusage.ingest(base, data=CCUSAGE_FIXTURE, force=True)
            self.assertEqual(r1["appended"], 2)
            r2 = cost_ccusage.ingest(base, data=CCUSAGE_FIXTURE, force=True)
            self.assertEqual(r2["appended"], 0)    # 幂等
            est = cost_ccusage.estimate_summary(base / "cost-ledger.jsonl")
            self.assertEqual(est["estimatedCostUsdTotal"], 0.75)
            self.assertEqual({m["member"] for m in est["byMember"]},
                             {"codex", "claude"})

    def test_same_day_growth_latest_wins_no_double_count(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            cost_ccusage.ingest(base, data=CCUSAGE_FIXTURE, force=True)
            grown = json.loads(json.dumps(CCUSAGE_FIXTURE))
            grown["daily"][0]["modelBreakdowns"][0]["cost"] = 0.40
            grown["daily"][0]["modelBreakdowns"][0]["inputTokens"] = 1600
            cost_ccusage.ingest(base, data=grown, force=True)
            est = cost_ccusage.estimate_summary(base / "cost-ledger.jsonl")
            self.assertEqual(est["estimatedCostUsdTotal"], 0.90)  # 0.40+0.50 非 1.15

    def test_price_map_skeleton_unpriced_is_none(self):
        self.assertEqual(cost_ccusage.estimate_cost(
            {"input": 1_000_000, "output": 100_000}, "claude-sonnet-5"), 4.5)
        self.assertIsNone(cost_ccusage.estimate_cost(
            {"input": 1_000_000}, "gpt-no-local-price"))  # 无价明标, 不编


class AcpProbeGuardTest(unittest.TestCase):
    def test_only_free_model_default(self):
        self.assertIn("free", acp_probe.FREE_DEFAULT)
        if not acp_probe.find_opencode():
            self.skipTest("opencode 未安装, 跳过二进制存在断言")


if __name__ == "__main__":
    unittest.main()
