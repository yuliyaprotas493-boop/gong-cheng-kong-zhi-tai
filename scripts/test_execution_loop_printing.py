#!/usr/bin/env python3
"""printing 打印输出簇特征化测试（外审修复20 第十三刀，拆前先立测试网）。

簇：print_reconcile、print_refill（reconcile/refill-plan 的人读+JSON
输出）。依赖仅 stdlib json，不读可变全局、无账本写、无文件写，只向
stdout 打印。批次门簇本刀仍避开：_BATCH_GATE_SELFTEST_BYPASS 被
_selftest 四处 global 重绑，整簇搬走后重绑只改 execution_loop 命名
空间、新模块内部仍读 False，行为漂移（隔离实验实证，见施工报告）；
干净处理须改 selftest 重绑接线，超出纯结构搬家口径。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须全绿）。
夹具为内存 dict，捕获 stdout，不读生产账本、不靠 monkeypatch。
跑法：python3 scripts/test_execution_loop_printing.py"""
import contextlib
import copy
import io
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402


def capture(fn, *args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ret = fn(*args)
    return ret, buf.getvalue()


def rep_of(**over):
    rep = {"at": "2026-12-20T04:00:00+08:00", "commitments": 3,
           "ledger_running": ["A"], "workers_running": ["w1"],
           "ok": True, "alerts": [], "note": "对账备注"}
    rep.update(over)
    return rep


def plan_of(**over):
    plan = {"at": "2026-12-20T04:00:00+08:00", "target_running": 4,
            "running_count": 1, "ledger_running_worker_ids": ["w1"],
            "workers_running": ["w1"], "unledgered_running_ids": [],
            "gap": 3, "recommend_count": 0, "recommend": [],
            "skipped": [], "alerts": [], "shrink_reasons": [],
            "note": "补满备注"}
    plan.update(over)
    return plan


class TestPrintReconcile(unittest.TestCase):
    def test_json_only(self):
        rep = rep_of()
        ret, out = capture(el.print_reconcile, rep, True)
        self.assertIsNone(ret)
        self.assertEqual(json.loads(out), rep)
        self.assertNotIn("对账 ", out.splitlines()[0])

    def test_human_ok_then_json_still_printed(self):
        # 现行为锁定：as_json=False 时人读行之后仍打印 JSON 全文
        rep = rep_of()
        ret, out = capture(el.print_reconcile, rep, False)
        self.assertIsNone(ret)
        lines = out.splitlines()
        self.assertEqual(
            lines[0],
            "对账 2026-12-20T04:00:00+08:00：账本承诺 3 条，"
            "账本在跑 ['A']，登记真在跑 ['w1']")
        self.assertEqual(lines[1], "✓ 对账无告警：承诺与登记对得上。")
        self.assertEqual(lines[2], "对账备注")
        self.assertEqual(json.loads("\n".join(lines[3:])), rep)

    def test_human_alerts_no_ok_line(self):
        rep = rep_of(ok=False, alerts=[
            {"type": "说了没派", "detail": "承诺 B 无登记"},
            {"type": "心跳过期", "detail": "w2 过期"}])
        _, out = capture(el.print_reconcile, rep, False)
        self.assertNotIn("✓", out)
        self.assertIn("  ✗ [说了没派] 承诺 B 无登记", out)
        self.assertIn("  ✗ [心跳过期] w2 过期", out)

    def test_empty_running_shows_wu(self):
        _, out = capture(el.print_reconcile,
                         rep_of(ledger_running=[], workers_running=None),
                         False)
        self.assertIn("账本在跑 无，登记真在跑 无", out)

    def test_input_not_mutated_and_unicode_unescaped(self):
        rep = rep_of()
        before = copy.deepcopy(rep)
        _, out = capture(el.print_reconcile, rep, True)
        self.assertEqual(rep, before)
        self.assertIn("对账备注", out)  # ensure_ascii=False

    def test_missing_keys_raise(self):
        with self.assertRaises(KeyError):
            capture(el.print_reconcile, {"at": "x"}, False)
        with self.assertRaises(KeyError):
            capture(el.print_reconcile,
                    rep_of(alerts=[{"type": "t"}]), False)


class TestPrintRefill(unittest.TestCase):
    def test_json_only(self):
        plan = plan_of()
        ret, out = capture(el.print_refill, plan, True)
        self.assertIsNone(ret)
        self.assertEqual(json.loads(out), plan)
        self.assertNotIn("补满计划", out)

    def test_human_minimal_then_json(self):
        plan = plan_of()
        _, out = capture(el.print_refill, plan, False)
        lines = out.splitlines()
        self.assertEqual(
            lines[0],
            "补满计划 2026-12-20T04:00:00+08:00：约定在跑 4 路，"
            "有账真在跑 1 路 ['w1']，登记真在跑 ['w1']（无账 无），"
            "应补 3 路，推荐 0 路")
        self.assertEqual(lines[1], "补满备注")
        self.assertEqual(json.loads("\n".join(lines[2:])), plan)
        for absent in ("→ 补派", "· 未推荐", "✗ 告警", "⚠ 警告",
                       "储备全被挡", "不依赖GLM储备候选", "缩路"):
            self.assertNotIn(absent, "\n".join(lines[:2]))

    def test_human_full(self):
        plan = plan_of(
            recommend_count=1,
            recommend=[{"id": "C1", "目标": "目标一", "负责席": "工部一席",
                        "审查席": "刑部", "下一动作": "跑 prepare"}],
            skipped=[{"id": "C2", "reason": "依赖未满足"}],
            alerts=["登记无账 w9"], warning="额度读数过期",
            reserve_blocked=True, nominal_pool_count=5,
            dispatchable_pool_count=0,
            reserve_action="先登记批次",
            shrink_reasons=["审查容量不足", "单日上限"],
            non_glm_reserve_candidates={
                "status": "available", "reason": "GLM 额度 0",
                "available_non_glm_seats": [
                    {"slug": "deepseek-1", "channel": "DeepSeek",
                     "quota_remain": "订阅内"}],
                "candidates": [
                    {"id": "C3", "splittable": True,
                     "suggested_subtasks": [{"type": "编码"},
                                            {"type": "审查"}],
                     "pairings": [{"owner_seat": "工部一席",
                                   "reviewer_seat": "刑部"}]},
                    {"id": "C4", "splittable": False,
                     "unsplittable_reason": "强耦合"}]})
        before = copy.deepcopy(plan)
        ret, out = capture(el.print_refill, plan, False)
        self.assertIsNone(ret)
        self.assertEqual(plan, before)
        for frag in ("  → 补派 C1「目标一」负责 工部一席 审查 刑部"
                     "（跑 prepare）",
                     "  · 未推荐 C2：依赖未满足",
                     "  ✗ 告警：登记无账 w9",
                     "  ⚠ 警告：额度读数过期",
                     "  · 储备全被挡：名义待派池 5 条、可派 0 条"
                     "（reserve_action：先登记批次）",
                     "  · 不依赖GLM储备候选[available]：GLM 额度 0"
                     "；可用非GLM席 deepseek-1(DeepSeek 剩订阅内)",
                     "    - C3 可拆建议：编码/审查"
                     "（工部一席施工+刑部审查），建议-only 不自动入账/派发",
                     "    - C4 不可拆：强耦合",
                     "缩路/未补满原因：审查容量不足；单日上限",
                     "补满备注"):
            self.assertIn(frag, out)

    def test_optional_fields_absent_defaults(self):
        plan = plan_of()
        del plan["ledger_running_worker_ids"]
        del plan["unledgered_running_ids"]
        _, out = capture(el.print_refill, plan, False)
        self.assertIn("有账真在跑 1 路 ，登记真在跑 ['w1']（无账 无）",
                      out)

    def test_cand_status_suppressed_and_no_seats(self):
        for cand in (None, {}, {"status": None},
                     {"status": "not_applicable"}):
            _, out = capture(el.print_refill,
                             plan_of(non_glm_reserve_candidates=cand),
                             False)
            self.assertNotIn("不依赖GLM储备候选",
                             out.split("补满备注")[0])
        _, out = capture(el.print_refill, plan_of(
            non_glm_reserve_candidates={
                "status": "none", "reason": "无可用席",
                "available_non_glm_seats": [], "candidates": []}), False)
        self.assertIn("  · 不依赖GLM储备候选[none]：无可用席\n", out)
        self.assertNotIn("可用非GLM席", out.split("补满备注")[0])

    def test_missing_keys_raise(self):
        with self.assertRaises(KeyError):
            capture(el.print_refill, {"at": "x"}, False)
        plan = plan_of()
        del plan["shrink_reasons"]
        with self.assertRaises(KeyError):
            capture(el.print_refill, plan, False)
        with self.assertRaises(KeyError):
            capture(el.print_refill,
                    plan_of(recommend=[{"id": "C1"}]), False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
