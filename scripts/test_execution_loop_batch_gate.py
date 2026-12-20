#!/usr/bin/env python3
"""批次门簇特征化测试（外审修复27 第二十刀批次门专项，拆前先立
测试网）。

簇：_BATCH_GATE_SELFTEST_BYPASS（可变全局，生产默认 False 硬拦）
+ _batch_gate_reason + _apply_batch_gate_to_plan
+ reserve_assessment + refill_plan，共 5 名。前十九刀避开本簇的
唯一原因是可变全局被 _selftest 四处 global 重绑：整簇纯搬走后
重绑只改 execution_loop 命名空间、新模块内部仍读 False 必漂移。
本刀专项接线：新模块 execution_loop_batch_gate 持有该可变全局
（函数体逐字搬移、仍读本模块全局），_selftest 四处重绑改走
模块属性访问（_batch_gate_module._BATCH_GATE_SELFTEST_BYPASS），
语义等价；execution_loop 不 re-export 该 bool 快照（快照会 stale
误读），只 re-export 4 函数。置位/打桩须打新模块路径。
全仓 grep：该全局外部引用零（仅原文件内部定义/两处读/selftest
四处重绑+docstring），无 monkeypatch/setattr 点。
依赖仅已切模块（helpers/supervisor_alerts/refill_facts/
rust_core/reserve_candidates/workers/ledger_read）+ stdlib Path，
不牵 mutate_ledger 账本写（reserve/refill 只读账本产计划/
评估，批次门只判不写），无循环导入。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须
全绿）。开关置位经函数 __globals__ 解析持有模块，拆前打
execution_loop、拆后打新模块，同一测试两口径都锁真持有者；
每例恢复 False。夹具全在临时目录，quota/bindings/kill 全指
临时路径，不读生产账本/quota、不写生产文件。
跑法：python3 scripts/test_execution_loop_batch_gate.py"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

NOW = el.now_dt("2026-12-19T15:00:00+08:00")


def _holder():
    """开关真持有者命名空间（拆前 execution_loop，拆后新模块）。"""
    return el._batch_gate_reason.__globals__


def set_bypass(value):
    _holder()["_BATCH_GATE_SELFTEST_BYPASS"] = value


def get_bypass():
    return _holder()["_BATCH_GATE_SELFTEST_BYPASS"]


def batch(bid, members, status="进行中", supervisor="sup-1"):
    return {"batch_id": bid, "成员承诺ids": members, "状态": status,
            "监督真id": supervisor}


def item(cid, status="待派", **extra):
    base = {"id": cid, "目标": f"夹具 {cid}", "授权来源": "隔离测试",
            "根目标及版本": "测试 v1", "范围/保留项": "只在临时目录",
            "预算": "零", "验收": "批次门口径正确", "负责席": "工部",
            "审查席": "刑部", "状态": status, "下一动作": "处置",
            "巡检时间": "2026-12-19T18:00:00+08:00", "证据路径": "ev.md",
            "创建时间": "2026-12-19T15:00:00+08:00",
            "更新时间": "2026-12-19T15:00:00+08:00", "优先级": 1,
            "依赖": [], "写锁": [], "待批准": False, "登记id": "",
            "可派": False, "阻塞原因": "", "领取": "", "曾在跑": True,
            "负责家族": "GLM", "审查家族": "MiniMax",
            "负责通道": "glm", "审查通道": "minimax"}
    base.update(extra)
    return base


class BatchGateCase(unittest.TestCase):
    def setUp(self):
        self.assertIs(get_bypass(), False, "生产默认硬拦，入例须为 False")
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ledger = self.dir / "commitments.json"
        self.workers = self.dir / "workers-live.json"
        self.workers.write_text('{"workers": []}', encoding="utf-8")
        self.kill = self.dir / "execution-loop.kill"

    def tearDown(self):
        set_bypass(False)
        self.tmp.cleanup()

    def quota_bindings(self):
        """能过家族/额度预检的夹具（同 test_queue_reserve 口径）。"""
        quota = self.dir / "quota-live.json"
        quota.write_text(json.dumps({
            "fetched_at": el.fmt_time(NOW), "stale": False, "providers": [
                {"provider": "glm", "ok": True, "raw": {"data": {"limits": [
                    {"remaining": 99}]}}},
                {"provider": "minimax", "ok": True, "lanes": [
                    {"remain_5h_pct": 99, "remain_week_pct": 99}]}]}),
            encoding="utf-8")
        bindings = self.dir / "seat-bindings.json"
        doc = {"schema": "seat-bindings/v1",
               "generatedAt": el.fmt_time(NOW), "seats": [
                   {"slug": "gongbu-2", "role": "工部", "family": "GLM",
                    "channel": "glm", "claimedProvider": "glm",
                    "verificationStatus": "未核实", "bindingVerified": False},
                   {"slug": "xingbu", "role": "刑部", "family": "MiniMax",
                    "channel": "minimax", "claimedProvider": "minimax",
                    "verificationStatus": "未核实",
                    "bindingVerified": False}]}
        doc["fingerprint"] = el.bindings_fingerprint(doc)
        bindings.write_text(json.dumps(doc, ensure_ascii=False),
                            encoding="utf-8")
        return quota, bindings

    def write_ledger(self, items, batches):
        doc = {"schema": "console-commitments/v1",
               "meta": {"daily_spawn": {}, "version": 1},
               "commitments": items, "batches": batches}
        doc["meta"]["fingerprint"] = el._ledger_fingerprint(doc)
        self.ledger.write_text(json.dumps(doc, ensure_ascii=False),
                               encoding="utf-8")
        return doc

    # ---- _batch_gate_reason ----
    def test_reason_no_batch_blocks(self):
        reason = el._batch_gate_reason({"commitments": []}, "T-1")
        self.assertIn("未入任何已登记批次", reason)
        self.assertIn("batch-register", reason)
        self.assertIn("T-1", reason)

    def test_reason_active_batch_with_supervisor_passes(self):
        doc = {"batches": [batch("B1", ["T-1"])]}
        self.assertIsNone(el._batch_gate_reason(doc, "T-1"))

    def test_reason_active_batch_without_supervisor_blocks(self):
        doc = {"batches": [batch("B1", ["T-1"], supervisor="  ")]}
        reason = el._batch_gate_reason(doc, "T-1")
        self.assertIn("监督真id为空", reason)
        self.assertIn("B1", reason)

    def test_reason_supervisor_interrupted_blocks(self):
        doc = {"batches": [batch("B1", ["T-1"], status="监督中断")]}
        reason = el._batch_gate_reason(doc, "T-1")
        self.assertIn("监督中断", reason)
        self.assertIn("supervisor-handover", reason)

    def test_reason_closed_batch_blocks(self):
        doc = {"batches": [batch("B1", ["T-1"], status="已收口")]}
        reason = el._batch_gate_reason(doc, "T-1")
        self.assertIn("均非进行中", reason)
        self.assertIn("B1=已收口", reason)

    def test_reason_any_active_batch_passes(self):
        doc = {"batches": [batch("B0", ["T-1"], status="已收口"),
                           batch("B1", ["T-1"])]}
        self.assertIsNone(el._batch_gate_reason(doc, "T-1"))

    def test_reason_member_id_coerced_to_str(self):
        doc = {"batches": [batch("B1", [123])]}
        self.assertIsNone(el._batch_gate_reason(doc, "123"))

    def test_reason_bypass_toggle_semantics(self):
        doc = {"commitments": []}
        self.assertIsNotNone(el._batch_gate_reason(doc, "T-1"))
        set_bypass(True)
        self.assertIsNone(el._batch_gate_reason(doc, "T-1"))
        set_bypass(False)
        self.assertIsNotNone(el._batch_gate_reason(doc, "T-1"))

    # ---- _apply_batch_gate_to_plan ----
    def test_apply_none_plan(self):
        self.assertIsNone(el._apply_batch_gate_to_plan({}, None))

    def test_apply_filters_recommend_and_quota_full(self):
        doc = {"batches": [batch("B1", ["T-IN"])]}
        plan = {"recommend": ["T-IN", "T-OUT"],
                "skipped": [
                    {"id": "T-OUT2", "code": "refill_quota_full"},
                    {"id": "T-IN", "code": "refill_quota_full"},
                    {"id": "T-OUT3", "code": "other_code"}]}
        out = el._apply_batch_gate_to_plan(doc, plan)
        self.assertIs(out, plan)
        self.assertEqual(plan["recommend"], ["T-IN"])
        by_id = {e["id"]: e for e in plan["skipped"]}
        self.assertEqual(by_id["T-OUT"]["code"], "batch_not_registered")
        self.assertIn("refill 不推荐未入批者", by_id["T-OUT"]["_reason"])
        self.assertEqual(by_id["T-OUT2"]["code"], "batch_not_registered")
        self.assertIn("refill 不计可派储备", by_id["T-OUT2"]["_reason"])
        self.assertEqual(by_id["T-IN"]["code"], "refill_quota_full")
        self.assertEqual(by_id["T-OUT3"]["code"], "other_code")

    def test_apply_bypass_leaves_plan_untouched(self):
        set_bypass(True)
        plan = {"recommend": ["T-OUT"],
                "skipped": [{"id": "T-OUT2", "code": "refill_quota_full"}]}
        out = el._apply_batch_gate_to_plan({"commitments": []}, plan)
        self.assertEqual(out["recommend"], ["T-OUT"])
        self.assertEqual(out["skipped"][0]["code"], "refill_quota_full")

    # ---- reserve_assessment / refill_plan（批次过滤全链）----
    def test_reserve_in_batch_dispatchable(self):
        quota, bindings = self.quota_bindings()
        doc = {"commitments": [item("T-IN")],
               "batches": [batch("B1", ["T-IN"])],
               "meta": {"daily_spawn": {}}}
        res = el.reserve_assessment(doc, 0, NOW, quota_live=quota,
                                    seat_bindings=bindings)
        self.assertEqual(res["dispatchable_ids"], ["T-IN"])
        self.assertEqual(res["dispatchable_pool_count"], 1)

    def test_reserve_not_in_batch_not_dispatchable(self):
        quota, bindings = self.quota_bindings()
        doc = {"commitments": [item("T-OUT")], "batches": [],
               "meta": {"daily_spawn": {}}}
        res = el.reserve_assessment(doc, 0, NOW, quota_live=quota,
                                    seat_bindings=bindings)
        self.assertEqual(res["dispatchable_pool_count"], 0)
        skipped = {e["id"]: e for e in res["skipped"]}
        self.assertEqual(skipped["T-OUT"]["code"], "batch_not_registered")
        self.assertIn("batch-register", skipped["T-OUT"]["reason"])

    def test_reserve_bypass_restores_dispatchable(self):
        quota, bindings = self.quota_bindings()
        doc = {"commitments": [item("T-OUT")], "batches": [],
               "meta": {"daily_spawn": {}}}
        set_bypass(True)
        res = el.reserve_assessment(doc, 0, NOW, quota_live=quota,
                                    seat_bindings=bindings)
        self.assertEqual(res["dispatchable_ids"], ["T-OUT"])

    def test_refill_in_batch_recommended(self):
        quota, bindings = self.quota_bindings()
        self.write_ledger([item("T-IN")], [batch("B1", ["T-IN"])])
        plan = el.refill_plan(self.ledger, self.workers, 2, NOW,
                              quota_live=quota, seat_bindings=bindings,
                              kill_switch=self.kill)
        self.assertEqual([r["id"] for r in plan["recommend"]], ["T-IN"])

    def test_refill_not_in_batch_not_recommended(self):
        quota, bindings = self.quota_bindings()
        self.write_ledger([item("T-OUT")], [])
        plan = el.refill_plan(self.ledger, self.workers, 2, NOW,
                              quota_live=quota, seat_bindings=bindings,
                              kill_switch=self.kill)
        self.assertEqual(plan["recommend"], [])
        skipped = {e["id"]: e for e in plan["skipped"]}
        self.assertIn("batch-register", skipped["T-OUT"]["reason"])
        self.assertEqual(plan["dispatchable_pool_count"], 0)

    def test_refill_bypass_restores_recommend(self):
        quota, bindings = self.quota_bindings()
        self.write_ledger([item("T-OUT")], [])
        set_bypass(True)
        plan = el.refill_plan(self.ledger, self.workers, 2, NOW,
                              quota_live=quota, seat_bindings=bindings,
                              kill_switch=self.kill)
        self.assertEqual([r["id"] for r in plan["recommend"]], ["T-OUT"])

    def test_refill_kill_switch_blocks_recommend(self):
        quota, bindings = self.quota_bindings()
        self.write_ledger([item("T-IN")], [batch("B1", ["T-IN"])])
        self.kill.write_text("kill", encoding="utf-8")
        plan = el.refill_plan(self.ledger, self.workers, 2, NOW,
                              quota_live=quota, seat_bindings=bindings,
                              kill_switch=self.kill)
        self.assertEqual(plan["recommend"], [])
        self.assertTrue(any("kill switch" in a for a in plan["alerts"]))

    def test_refill_illegal_ttl_refused(self):
        with self.assertRaises(ValueError) as ctx:
            el.refill_plan(self.ledger, self.workers, 2, NOW, ttl_sec=0,
                           kill_switch=self.kill)
        self.assertIn("心跳口径", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
