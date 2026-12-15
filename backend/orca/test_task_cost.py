#!/usr/bin/env python3
"""真测: task_state_machine (BullMQ 机制/DBOS 去重) + cost_ledger 聚合/CSV。

跑: python3 -m unittest test_task_cost -v
真实账本只读复制到临时目录测, 不碰线上 cost-ledger.jsonl。
"""
import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "channels"))  # 公开仓布局: channel_tasks 在 backend/channels/

import cost_ledger  # noqa: E402
from channel_tasks import ChannelTasks  # noqa: E402
from task_state_machine import (  # noqa: E402
    BlockedError, ChannelTaskBridge, ConflictError, InvalidTransitionError,
    TaskStateMachine,
)

HERE = Path(__file__).resolve().parent


class FakeClock:
    def __init__(self, t=1_700_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, sec):
        self.t += sec


class TaskStateMachineTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.m = TaskStateMachine(now_fn=self.clock, lease_sec=60)

    def test_lifecycle_and_illegal_edges(self):
        t = self.m.add_task("写报告", owner="小明")
        self.assertEqual((t["state"], t["waiting_reason"]), ("waiting", "queue"))
        with self.assertRaises(InvalidTransitionError):
            self.m.complete(t["id"])  # 没 active 不能完成
        claimed = self.m.claim_next("w1")
        self.assertEqual(claimed["id"], t["id"])
        self.assertEqual(claimed["state"], "active")
        self.assertTrue(claimed["lease_token"])
        done = self.m.complete(t["id"], result="ok",
                               lease_token=claimed["lease_token"])
        self.assertEqual((done["state"], done["result"]), ("completed", "ok"))
        with self.assertRaises(InvalidTransitionError):
            self.m.pause(t["id"])  # 终态不可暂停
        self.assertIsNone(self.m.claim_next("w1"))

    def test_priority_and_expedite_jump_queue(self):
        a = self.m.add_task("普通", priority=0)
        b = self.m.add_task("重要", priority=10)
        c = self.m.add_task("同级后到", priority=10)
        self.assertEqual([t["id"] for t in self.m.ready_queue()],
                         [b["id"], c["id"], a["id"]])  # 高优先, 同级 FIFO
        self.m.expedite(a["id"])  # 插队到最前
        self.assertEqual(self.m.ready_queue()[0]["id"], a["id"])
        self.assertEqual(self.m.claim_next("w")["id"], a["id"])
        with self.assertRaises(InvalidTransitionError):
            self.m.expedite(a["id"])  # 已 active 不能插队

    def test_parent_waits_children_then_wakes(self):
        parent = self.m.add_task("父任务")
        self.m.claim_next("w")
        child1 = self.m.delegate(parent["id"], "子一", owner="小红")
        child2 = self.m.delegate(parent["id"], "子二", owner="小刚")
        p = self.m.get(parent["id"])
        self.assertEqual((p["state"], p["waiting_reason"]),
                         ("waiting", "children"))
        self.assertNotIn(parent["id"],
                         [t["id"] for t in self.m.ready_queue()])
        with self.assertRaises(BlockedError):
            self.m.complete(parent["id"])  # 子没完父不能完成
        for child in (child1, child2):
            claimed = self.m.claim_next("w")
            self.assertEqual(claimed["id"], child["id"])
            self.m.complete(child["id"], lease_token=claimed["lease_token"])
        p = self.m.get(parent["id"])
        self.assertEqual((p["state"], p["waiting_reason"]), ("waiting", "queue"))
        self.assertEqual(self.m.claim_next("w")["id"], parent["id"])

    def test_failed_child_blocks_parent_until_resumed(self):
        parent = self.m.add_task("父")
        self.m.claim_next("w")
        child = self.m.delegate(parent["id"], "子")
        claimed = self.m.claim_next("w")
        self.m.fail(child["id"], "炸了", lease_token=claimed["lease_token"])
        p = self.m.get(parent["id"])
        self.assertEqual((p["state"], p["waiting_reason"]),
                         ("waiting", "children"))  # 子失败父继续等, 不假装完成
        self.m.resume(child["id"])
        claimed = self.m.claim_next("w")
        self.m.complete(child["id"], lease_token=claimed["lease_token"])
        self.assertEqual(self.m.get(parent["id"])["waiting_reason"], "queue")

    def test_pause_resume_cancel_branch(self):
        parent = self.m.add_task("父")
        self.m.claim_next("w")
        child = self.m.delegate(parent["id"], "子")
        grand = self.m.add_task("孙", parent_id=child["id"])
        paused = self.m.pause(parent["id"], branch=True)
        self.assertEqual({t["id"] for t in paused},
                         {parent["id"], child["id"], grand["id"]})
        self.assertEqual(self.m.ready_queue(), [])
        self.m.resume(parent["id"], branch=True)
        # 孙可领; 子/父有未完后代回 waiting(children)
        self.assertEqual([t["id"] for t in self.m.ready_queue()], [grand["id"]])
        cancelled = self.m.cancel(parent["id"])
        self.assertEqual({t["id"] for t in cancelled},
                         {parent["id"], child["id"], grand["id"]})
        self.assertEqual(self.m.counts()["cancelled"], 3)
        with self.assertRaises(InvalidTransitionError):
            self.m.cancel(parent["id"])

    def test_retry_backoff_respects_delay(self):
        t = self.m.add_task("易失败", max_attempts=3)
        claimed = self.m.claim_next("w")
        out = self.m.fail(t["id"], "超时", lease_token=claimed["lease_token"],
                          retryable=True, backoff_base_sec=10)
        self.assertEqual(out["state"], "waiting")
        self.assertEqual(self.m.ready_queue(), [])  # 退避期内不可领
        self.clock.advance(11)
        claimed = self.m.claim_next("w")
        self.assertEqual(claimed["attempts"], 2)
        out = self.m.fail(t["id"], "又超时",
                          lease_token=claimed["lease_token"],
                          retryable=True, backoff_base_sec=10)
        self.assertAlmostEqual(out["delay_until"] - self.clock.t, 20)  # 指数退避
        self.clock.advance(21)
        claimed = self.m.claim_next("w")
        out = self.m.fail(t["id"], "第三次", lease_token=claimed["lease_token"],
                          retryable=True)
        self.assertEqual(out["state"], "failed")  # attempts 用完落 failed

    def test_idempotency_key_and_step_checkpoint_dedupe(self):
        a = self.m.add_task("发消息", idempotency_key="msg-1")
        b = self.m.add_task("发消息(重试提交)", idempotency_key="msg-1")
        self.assertEqual(a["id"], b["id"])
        self.assertTrue(b["deduplicated"])
        self.assertEqual(len(self.m.list_tasks()), 1)
        with self.assertRaises(ConflictError):
            self.m.add_task("别的", task_id=a["id"])
        r1 = self.m.record_step(a["id"], "sent", {"msgId": 42})
        r2 = self.m.record_step(a["id"], "sent", {"msgId": 99})
        self.assertFalse(r1["deduplicated"])
        self.assertTrue(r2["deduplicated"])
        self.assertEqual(self.m.get_step(a["id"], "sent"), {"msgId": 42})

    def test_crash_recovery_and_lease_fencing(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "task-state.json"
            m1 = TaskStateMachine(path, now_fn=self.clock, lease_sec=60)
            t = m1.add_task("长任务")
            claimed = m1.claim_next("worker-A")
            old_token = claimed["lease_token"]
            m1.record_step(t["id"], "step1", "done")
            # 崩溃: 新进程读同一文件, 租约未过期不回收
            self.clock.advance(30)
            m2 = TaskStateMachine(path, now_fn=self.clock, lease_sec=60)
            self.assertEqual(m2.recover(), [])
            self.assertEqual(m2.get(t["id"])["state"], "active")
            # 租约过期 -> 回收续跑, 检查点还在
            self.clock.advance(31)
            self.assertEqual(m2.recover(), [t["id"]])
            self.assertTrue(m2.has_step(t["id"], "step1"))
            reclaimed = m2.claim_next("worker-B")
            self.assertEqual(reclaimed["attempts"], 2)
            self.assertNotEqual(reclaimed["lease_token"], old_token)
            with self.assertRaises(ConflictError):
                m2.complete(t["id"], lease_token=old_token)  # 旧 worker 被 fencing
            done = m2.complete(t["id"], result="续跑完成",
                               lease_token=reclaimed["lease_token"])
            self.assertEqual(done["state"], "completed")

    def test_heartbeat_keeps_lease_alive(self):
        t = self.m.add_task("活着")
        claimed = self.m.claim_next("w")
        self.clock.advance(50)
        self.m.heartbeat(t["id"], claimed["lease_token"])
        self.clock.advance(50)  # 距心跳 50s < 60s 租约
        self.assertEqual(self.m.recover(), [])


class ChannelBridgeTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.channel = ChannelTasks()
        self.channel.create_channel("研发", lead="小明",
                                    members=["小红", "小刚"], channel_id="dev")
        self.machine = TaskStateMachine(now_fn=self.clock)
        self.bridge = ChannelTaskBridge(self.channel, self.machine)

    def test_import_claim_priority_complete_sync(self):
        t1 = self.channel.post_message("dev", "普通活")
        t2 = self.channel.post_message("dev", "@小红 急活")
        out = self.bridge.import_channel_tasks()
        self.assertEqual(sorted(out["created"]), sorted([t1["id"], t2["id"]]))
        again = self.bridge.import_channel_tasks()  # 幂等导入不新建
        self.assertEqual(again["created"], [])
        self.bridge.expedite(t2["id"])  # 插队只动侧车优先级
        claimed = self.bridge.claim_next("w1")
        self.assertEqual(claimed["id"], t2["id"])
        self.assertEqual(self.channel.get_task(t2["id"])["state"], "running")
        self.bridge.complete(t2["id"], result="done",
                             lease_token=claimed["lease_token"])
        self.assertEqual(self.channel.get_task(t2["id"])["state"], "completed")
        self.assertEqual(self.machine.get(t2["id"])["state"], "completed")
        self.assertEqual(self.bridge.claim_next("w1")["id"], t1["id"])

    def test_delegate_parent_waits_and_cancel_branch_sync(self):
        root = self.channel.post_message("dev", "大活")
        self.channel.start(root["id"])
        child = self.channel.delegate(root["id"], "小红", "子活")
        self.bridge.import_channel_tasks()
        p = self.machine.get(root["id"])
        self.assertEqual((p["state"], p["waiting_reason"]),
                         ("waiting", "children"))
        claimed = self.bridge.claim_next("w")
        self.assertEqual(claimed["id"], child["id"])
        self.bridge.complete(child["id"], lease_token=claimed["lease_token"])
        # 频道侧父回 queued, 镜像同步为 waiting(queue)
        self.assertEqual(self.channel.get_task(root["id"])["state"], "queued")
        self.assertEqual(self.machine.get(root["id"])["waiting_reason"], "queue")
        self.bridge.cancel(root["id"])
        self.assertEqual(self.channel.get_task(root["id"])["state"], "cancelled")
        self.assertEqual(self.machine.get(root["id"])["state"], "cancelled")
        self.assertEqual(self.machine.get(child["id"])["state"], "completed")


def _row(**kw):
    base = {"schema": "cost-ledger/v1", "id": kw.pop("id", "x"),
            "ts": "2026-12-15T00:00:00Z", "collectedAt": "2026-12-15T01:00:00Z",
            "who": "小明", "agent": "codex", "sessionId": "s1",
            "model": "m1", "tokens": {"input": 100, "output": 10,
                                       "cacheRead": 0, "cacheWrite": 0,
                                       "reasoning": 0, "total": 110},
            "cumulativeTokens": None, "sourceCostUsd": None,
            "source": "test", "kind": "delta", "coverage": "",
            "countInTotals": True}
    base.update(kw)
    return base


class CostAggregateTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.ledger = self.dir / "cost-ledger.jsonl"
        rows = [
            # delta: collectedAt 2026-12-14T17:30Z = 上海 12-15 01:30
            _row(id="d1", collectedAt="2026-12-14T17:30:00Z",
                 sourceCostUsd=0.5),
            _row(id="d2", who="小红", agent="claude-code", model="m2",
                 collectedAt="2026-12-15T02:00:00Z",
                 tokens={"input": 200, "output": 20, "cacheRead": 0,
                         "cacheWrite": 0, "reasoning": 0, "total": 220}),
            # initial 快照: 起始未知, 不归日
            _row(id="i1", kind="initial-snapshot",
                 tokens={"input": 1000, "output": 100, "cacheRead": 0,
                         "cacheWrite": 0, "reasoning": 0, "total": 1100}),
            # ccusage 估算: 同日同人同模型两行, 取最新 (长大后) 不双计
            _row(id="e1", kind="ccusage-daily-estimate", countInTotals=False,
                 date="2026-12-15", estimatedCostUsd=1.0,
                 cost_source="price_map_estimate",
                 collectedAt="2026-12-15T01:00:00Z",
                 tokens={"input": 90, "output": 9, "cacheRead": 0,
                         "cacheWrite": 0, "reasoning": 0, "total": 99}),
            _row(id="e2", kind="ccusage-daily-estimate", countInTotals=False,
                 date="2026-12-15", estimatedCostUsd=1.5,
                 cost_source="price_map_estimate",
                 collectedAt="2026-12-15T03:00:00Z",
                 tokens={"input": 100, "output": 10, "cacheRead": 0,
                         "cacheWrite": 0, "reasoning": 0, "total": 110}),
            # observation: 不进合计
            _row(id="o1", kind="context-compact-observation",
                 countInTotals=False, tokens={"total": None}),
        ]
        self.ledger.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8")
        cfg = {"schema": "cost-config/v1", "effectiveFrom": "2026-12-15",
               "basis": "测试口径: 订阅摊销估算非实付",
               "amortization": {"method": "monthlyFee*tokens/periodTokens"},
               "channels": [
                   {"id": "sub-codex", "label": "订阅", "billingType": "subscription",
                    "currency": "USD", "monthlyFee": 20,
                    "allocationPeriodTokens": 12100,
                    "match": {"agents": ["codex"]}, "status": "已填月费"},
                   {"id": "metered-claude", "label": "按量", "billingType": "metered",
                    "currency": "USD",
                    "ratesPer1M": {"input": None, "output": None,
                                   "cacheRead": None, "cacheWrite": None,
                                   "reasoning": None},
                    "match": {"agents": ["claude-code"]}, "status": "待填实价"},
               ]}
        (self.dir / "cost_config.json").write_text(
            json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        self.td.cleanup()

    def test_aggregate_three_dims_estimate_vs_actual(self):
        agg = cost_ledger.aggregate(self.ledger)
        self.assertEqual(agg["countedRows"], 3)
        self.assertEqual(agg["estimateRowsDeduped"], 1)  # e1 被 e2 取代
        self.assertEqual(agg["observationRowsExcluded"], 1)
        t = agg["totals"]
        self.assertEqual(t["total"], 110 + 220 + 1100)  # 估算 token 不双计
        self.assertEqual(t["estimateTotalTokens"], 110)
        self.assertEqual(t["estimatedCostUsd"], 1.5)
        self.assertEqual(t["recordedSourceCostUsdPartial"], 0.5)
        self.assertIsNone(t["actualPaidUsd"])  # 实付无数据, 不拿估算冒充
        by_person = {r["key"]: r for r in agg["byPerson"]}
        self.assertEqual(by_person["小明"]["total"], 1210)
        self.assertEqual(by_person["小红"]["total"], 220)
        self.assertEqual(by_person["小明"]["estimatedCostUsd"], 1.5)
        by_model = {r["key"]: r for r in agg["byModel"]}
        self.assertEqual(by_model["m1"]["total"], 1210)
        self.assertEqual(by_model["m2"]["total"], 220)
        by_day = {r["key"]: r for r in agg["byDay"]}
        self.assertEqual(by_day["2026-12-15"]["total"], 330)  # 两条 delta 归上海日
        self.assertEqual(by_day[cost_ledger.UNDATED]["total"], 1100)
        self.assertEqual(by_day["2026-12-15"]["estimatedCostUsd"], 1.5)

    def test_subscription_amortization_labeled_estimate(self):
        agg = cost_ledger.aggregate(self.ledger)
        chans = {c["id"]: c for c in agg["channels"]}
        # codex token 1210, 月费 20 摊 12100 -> 2.0 估算
        self.assertEqual(chans["sub-codex"]["amount"], 2.0)
        self.assertTrue(chans["sub-codex"]["isEstimate"])
        self.assertIn("摊销", chans["sub-codex"]["amountStatus"])
        self.assertIsNone(chans["metered-claude"]["amount"])  # 待填不编
        self.assertEqual(agg["amortization"]["unknownAmountChannels"],
                         ["metered-claude"])
        self.assertTrue(agg["amortization"]["isEstimate"])
        self.assertEqual(agg["amortization"]["reconciliationDiff"], 0)

    def test_filters_and_csv_export(self):
        agg = cost_ledger.aggregate(self.ledger, person="小红")
        self.assertEqual(agg["totals"]["total"], 220)
        agg = cost_ledger.aggregate(self.ledger, date_from="2026-12-15",
                                    date_to="2026-12-15")
        self.assertEqual(agg["totals"]["total"], 330)  # 未归日行被区间排除
        out = self.dir / "agg.csv"
        text = cost_ledger.export_csv(cost_ledger.aggregate(self.ledger), out)
        self.assertEqual(out.read_text(encoding="utf-8"), text)
        rows = list(csv.DictReader(io.StringIO(text)))
        dims = {r["dimension"] for r in rows}
        self.assertEqual(dims, {"person", "model", "day", "channel"})
        person = {r["key"]: r for r in rows if r["dimension"] == "person"}
        self.assertEqual(person["小明"]["totalTokens"], "1210")
        self.assertEqual(person["小明"]["estimatedCostUsd"], "1.5")
        self.assertEqual(person["小明"]["actualPaidUsd"], "")  # 实付恒空明标
        chan = {r["key"]: r for r in rows if r["dimension"] == "channel"}
        self.assertEqual(chan["sub-codex"]["estimatedCostUsd"], "2.0")
        self.assertIn("摊销估算非实付", chan["sub-codex"]["basis"])
        self.assertEqual(chan["metered-claude"]["estimatedCostUsd"], "")

    def test_cli_aggregate_csv(self):
        out = self.dir / "cli.csv"
        r = subprocess.run(
            [sys.executable, str(HERE / "cost_ledger.py"), "--aggregate",
             "--by", "day"], capture_output=True, text=True, cwd=self.dir)
        # CLI 默认读本目录真实账本, 这里只验它能跑通出 JSON 结构
        self.assertEqual(r.returncode, 0, r.stderr)
        payload = json.loads(r.stdout)
        self.assertEqual(payload["schema"], "cost-aggregate/v1")
        self.assertIsNotNone(payload["byDay"])
        self.assertFalse(out.exists())

    def test_real_ledger_copy_reconciles_with_summary(self):
        real = HERE / "cost-ledger.jsonl"
        if not real.exists():
            self.skipTest("no real ledger")
        copy = self.dir / "real-copy.jsonl"
        shutil.copy(real, copy)
        agg = cost_ledger.aggregate(copy, config_path=HERE / "cost_config.json",
                                    base=HERE)
        summ = cost_ledger.summary(copy)
        self.assertEqual(agg["totals"]["total"], summ["totals"]["total"])
        self.assertEqual(agg["countedRows"], summ["countedRows"])
        self.assertEqual(sum(r["total"] for r in agg["byPerson"]),
                         summ["totals"]["total"])
        self.assertEqual(sum(r["total"] for r in agg["byDay"]),
                         summ["totals"]["total"])
        self.assertIsNone(agg["totals"]["actualPaidUsd"])
        self.assertEqual(agg["amortization"]["reconciliationDiff"], 0)


if __name__ == "__main__":
    unittest.main()
