#!/usr/bin/env python3
"""test_idle_refill_patrol.py — 空闲补派影子接巡检（succession_probe）集成测。

夹具复用 test_succession_probe.ProbeCase（临时目录、真 refill 预检、
不碰真账本）。断言：巡检轮影子记录真产生并落盘 would_dispatch、
不真派发（账本字节不变、无 claim/迁状态、dispatch_list 空）、
不改 wake/exit 判定、--no-trace 纯只读不落影子日志、影子判定
失败明标 ok=false/idle_stuck=None 不假绿且不崩探针。

跑法：python3 scripts/test_idle_refill_patrol.py
"""
import hashlib
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_succession_probe import ProbeCase, item  # noqa: E402


class IdleShadowPatrolCase(ProbeCase):
    def shadow_log(self):
        return self.dir / "idle-refill-shadow.jsonl"

    def ledger_sha(self):
        return hashlib.sha256(self.ledger.read_bytes()).hexdigest()

    def test_patrol_records_shadow_without_dispatching(self):
        # 待派可领 1 条、在跑 0、target 4 => gap>0 且 recommend 非空
        self.write_ledger([item("A-1", "待派")])
        before = self.ledger_sha()
        proc, out = self.run_probe()
        sh = out["idle_refill_shadow"]
        self.assertTrue(sh["ok"], sh)
        self.assertEqual(sh["mode"], "shadow")
        self.assertTrue(sh["shadow_only"])
        self.assertTrue(sh["idle_stuck"], sh)
        self.assertEqual([w["id"] for w in sh["would_dispatch"]], ["A-1"])
        self.assertEqual(sh["dispatch_list"], [])  # 不真派、无正式清单
        self.assertTrue(sh["logged"])
        # 影子日志真落盘且行内 would_dispatch 一致
        rows = [json.loads(ln) for ln in
                self.shadow_log().read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual([w["id"] for w in rows[0]["would_dispatch"]],
                         ["A-1"])
        self.assertTrue(rows[0]["logged"])
        # 不真派发：账本字节不变（无 claim/迁状态/写账本）
        self.assertEqual(self.ledger_sha(), before)
        # 影子动作 wake=false 可见；wake/exit 仍由既有待派可领决定
        acts = [a for a in out["actions"]
                if a["category"] == "空闲补派影子"]
        self.assertEqual(len(acts), 1)
        self.assertFalse(acts[0]["wake"])
        self.assertIn("A-1", acts[0]["reason"])
        self.assertTrue(out["wake_agent"])
        self.assertEqual(proc.returncode, 1)
        # 同状态第二轮：影子去重不刷屏，账本仍不变
        proc2, out2 = self.run_probe(now="2026-12-19T15:15:00+08:00")
        self.assertTrue(out2["idle_refill_shadow"]["deduped"])
        self.assertEqual(len(self.shadow_log().read_text(
            encoding="utf-8").splitlines()), 1)
        self.assertEqual(self.ledger_sha(), before)
        # 留痕带影子摘要
        trace = [json.loads(ln) for ln in
                 (self.dir / "succession-probe.jsonl").read_text(
                     encoding="utf-8").splitlines()]
        self.assertTrue(trace[-1]["idle_refill_shadow"]["idle_stuck"])

    def test_no_trace_pure_readonly_no_shadow_log(self):
        self.write_ledger([item("A-1", "待派")])
        before = self.ledger_sha()
        p1, out1 = self.run_probe(extra=("--no-trace",))
        p2, out2 = self.run_probe(extra=("--no-trace",))
        self.assertEqual(p1.stdout, p2.stdout)  # 逐字节一致不破
        sh = out1["idle_refill_shadow"]
        self.assertTrue(sh["idle_stuck"])
        self.assertFalse(sh["logged"])
        self.assertIn("--no-trace", sh["log_note"])
        self.assertFalse(self.shadow_log().exists())
        self.assertEqual(self.ledger_sha(), before)

    def _assert_shadow_same_params_blocked(self, extra, field):
        # 刑部条件1回归：预检参数为 0 时 queue dispatchable=0，
        # 影子须同参判定 idle_stuck=false/would_dispatch 空，
        # 不得假阳性「本会派」
        self.write_ledger([item("A-1", "待派")])
        before = self.ledger_sha()
        proc, out = self.run_probe(extra=extra)
        self.assertEqual(out["queue"]["dispatchable_pool_count"], 0, out)
        sh = out["idle_refill_shadow"]
        self.assertTrue(sh["ok"], sh)
        self.assertEqual(sh[field], 0, sh)
        self.assertFalse(sh["idle_stuck"], sh)
        self.assertEqual(sh["would_dispatch"], [], sh)
        self.assertEqual(sh["recommend_count"], 0, sh)
        self.assertEqual(sh["dispatch_list"], [])
        self.assertEqual([a for a in out["actions"]
                          if a["category"] == "空闲补派影子"], [])
        self.assertEqual(self.ledger_sha(), before)

    def test_review_capacity_zero_shadow_not_false_positive(self):
        self._assert_shadow_same_params_blocked(
            ("--review-capacity", "0"), "review_capacity")

    def test_daily_spawn_limit_zero_shadow_not_false_positive(self):
        self._assert_shadow_same_params_blocked(
            ("--daily-spawn-limit", "0"), "daily_spawn_limit")

    def test_no_idle_stuck_no_shadow_action(self):
        self.write_ledger([item("A-1", "完成")])
        proc, out = self.run_probe()
        sh = out["idle_refill_shadow"]
        self.assertTrue(sh["ok"], sh)
        self.assertFalse(sh["idle_stuck"])
        self.assertEqual(sh["would_dispatch"], [])
        self.assertEqual([a for a in out["actions"]
                          if a["category"] == "空闲补派影子"], [])
        self.assertEqual(proc.returncode, 0)

    def test_shadow_failure_marked_not_fake_green(self):
        # 影子日志路径指向目录 => append 失败，须明标未知不假绿、
        # 不崩探针、不改既有 wake/exit
        self.write_ledger([item("A-1", "待派")])
        before = self.ledger_sha()
        proc, out = self.run_probe(
            extra=("--idle-shadow-log", str(self.dir)))
        sh = out["idle_refill_shadow"]
        self.assertFalse(sh["ok"])
        self.assertIsNone(sh["idle_stuck"])
        self.assertIn("不假绿", sh["error"])
        self.assertEqual(sh["dispatch_list"], [])
        acts = [a for a in out["actions"]
                if a["category"] == "空闲补派影子"]
        self.assertEqual(len(acts), 1)
        self.assertFalse(acts[0]["wake"])
        self.assertTrue(out["wake_agent"])  # 待派可领既有判定不变
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.ledger_sha(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
