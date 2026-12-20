#!/usr/bin/env python3
"""refill 事实/判定簇特征化测试（外审修复16 第九刀，拆前先立测试网）。

簇：_refill_item_facts/_refill_facts/_refill_decide/_refill_skip_detail/
_refill_skip_reason/_dispatchable_from_refill 及常量 _QUOTA_BLOCK_CODES。
依赖仅已切模块（helpers/claim_decide/quota/transition/prepare_facts）
+stdlib，不读原文件可变全局；_rust_refill_check 已抽至
execution_loop_rust_core，不在本簇。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须全绿）。
夹具全为内存 dict 与临时目录，不读生产账本/quota-live/seat-bindings 真值。
跑法：python3 scripts/test_execution_loop_refill_facts.py"""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

TZ8 = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=TZ8)
DAY = "2026-12-20"


def ok_quota():
    return {"state": "ok", "stale": False, "fetchedAgeSec": 60,
            "providers": [
                {"provider": "deepseek", "ok": True, "remain_pct": 50},
                {"provider": "glm", "ok": True, "remain_pct": 50}]}


def ok_shared():
    return (ok_quota(),
            {"source": "/tmp/q.json", "error_type": None,
             "fetched_at": "2026-12-20T11:59:00+08:00", "age_sec": 60},
            None, None)


def item(cid, **over):
    d = {"id": cid, "状态": "待派", "优先级": 5,
         "创建时间": "2026-12-20T00:00:00+08:00", "依赖": [],
         "写锁": [], "可派": True, "负责席": "bingbu",
         "审查席": "xingbu", "负责家族": "deepseek",
         "审查家族": "glm", "负责通道": "deepseek", "审查通道": "glm"}
    d.update(over)
    return d


def decide(items, running=0, target=2, shared=None, **kw):
    doc = {"meta": kw.pop("meta", {}), "commitments": items}
    facts = el._refill_facts(doc, running, target, NOW,
                             shared=shared or ok_shared(), **kw)
    return el._refill_decide(facts)


class ConstantsTest(unittest.TestCase):
    def test_quota_block_codes_exact(self):
        self.assertEqual(el._QUOTA_BLOCK_CODES, {
            "remain_exhausted", "remain_unknown", "provider_missing",
            "provider_not_ok", "quota_missing", "quota_unreadable",
            "quota_bad_structure", "quota_stale", "quota_fetched_missing",
            "quota_fetched_future", "quota_fetched_stale"})


class RefillItemFactsTest(unittest.TestCase):
    def test_basic_fields(self):
        it = item("A", 优先级=5, 依赖=["X", 7], 写锁=["./scripts/a.py/"],
                  待批准=True)
        f = el._refill_item_facts(it)
        self.assertEqual(f["id"], "A")
        self.assertEqual(f["status"], "待派")
        self.assertEqual(f["priority"], 5.0)
        self.assertEqual(f["createdAt"], "2026-12-20T00:00:00+08:00")
        self.assertIs(f["pendingApproval"], True)
        self.assertEqual(f["depends"], ["X", "7"])
        self.assertEqual(f["locksNormalized"], ["scripts/a.py"])
        self.assertIs(f["dispatchable"], True)
        self.assertIs(f["_item"], it)
        self.assertEqual(f["owner"], "bingbu")
        self.assertEqual(f["reviewer"], "xingbu")
        self.assertEqual(f["ownerFamilyRaw"], "deepseek")
        self.assertEqual(f["reviewerChannelRaw"], "glm")
        self.assertIsNone(f["claim"]["tokenHash"])
        self.assertIn(["id", "A"], f["fields"])

    def test_priority_normalization(self):
        for raw, want in [(None, 100), (True, 100), ("3", 100),
                          (float("nan"), 100.0), (float("inf"), 100.0),
                          (float("-inf"), 100.0), (2.5, 2.5), (-1, -1.0),
                          (0, 0.0)]:
            got = el._refill_item_facts({"id": "A", "优先级": raw})
            self.assertEqual(got["priority"], want, raw)
        self.assertEqual(el._refill_item_facts({"id": "A"})["priority"], 100)

    def test_priority_huge_int_raises(self):
        # 现行为特征化：超大整数 float() 与 copysign 均 OverflowError。
        with self.assertRaises(OverflowError):
            el._refill_item_facts({"id": "A", "优先级": 10 ** 400})

    def test_non_list_depends_locks_and_missing_fields(self):
        f = el._refill_item_facts({"依赖": "X", "写锁": "scripts/a.py"})
        self.assertEqual(f["id"], "")
        self.assertEqual(f["status"], "")
        self.assertEqual(f["depends"], [])
        self.assertEqual(f["locksNormalized"], [])
        self.assertIs(f["dispatchable"], False)
        self.assertEqual(f["reviewer"], "")

    def test_claim_facts_passthrough(self):
        it = item("A", 领取={"holder": "w1", "token_hash": "abc",
                             "expires_at": "2026-12-20T13:00:00+08:00"})
        claim = el._refill_item_facts(it)["claim"]
        self.assertEqual(claim["tokenHash"], "abc")
        self.assertEqual(claim["_holder"], "w1")
        self.assertEqual(claim["_expiresAtRaw"],
                         "2026-12-20T13:00:00+08:00")
        self.assertEqual(int(claim["expiresAtUs"]),
                         claim["expiresAt"] * 1_000_000)


class RefillFactsTest(unittest.TestCase):
    def test_shared_facts_assembly(self):
        doc = {"meta": {"daily_spawn": {DAY: 7}},
               "commitments": [item("A"), {"id": "B", "状态": "完成"}]}
        f = el._refill_facts(doc, 1, 3, NOW, shared=ok_shared())
        self.assertEqual(f["now"], int(NOW.timestamp()))
        self.assertEqual(f["nowUs"], str(int(NOW.timestamp()) * 1_000_000))
        self.assertEqual((f["target"], f["runningCount"]), (3, 1))
        self.assertIs(f["killOn"], False)
        self.assertEqual(f["dailySpawnLimit"], 50)
        self.assertEqual(f["spawnedToday"], 7)
        self.assertEqual(f["_spawned_today"], 7)
        self.assertEqual(f["reviewCapacity"], 3)
        self.assertEqual(f["quota"]["state"], "ok")
        self.assertIsNone(f["bindings"])
        self.assertEqual(f["quotaMeta"],
                         {"source": "/tmp/q.json", "errorType": ""})
        self.assertIsNone(f["bindingsMeta"])
        self.assertEqual([i["id"] for i in f["items"]], ["A", "B"])

    def test_none_limits_and_missing_meta(self):
        f = el._refill_facts({"commitments": []}, 0, 2, NOW,
                             review_capacity=None, daily_spawn_limit=None,
                             kill_on=True, shared=ok_shared())
        self.assertIsNone(f["dailySpawnLimit"])
        self.assertIsNone(f["reviewCapacity"])
        self.assertIs(f["killOn"], True)
        self.assertEqual(f["spawnedToday"], 0)

    def test_malformed_daily_spawn_fail_closed(self):
        doc = {"meta": {"daily_spawn": {DAY: "many"}}, "commitments": []}
        with self.assertRaises(ValueError):
            el._refill_facts(doc, 0, 2, NOW, shared=ok_shared())

    def test_shared_none_reads_given_temp_paths_only(self):
        with tempfile.TemporaryDirectory() as td:
            f = el._refill_facts(
                {"meta": {}, "commitments": []}, 0, 2, NOW,
                quota_live=Path(td) / "q.json",
                seat_bindings=Path(td) / "b.json")
        self.assertEqual(f["quota"]["state"], "missing")
        self.assertTrue(f["quotaMeta"]["source"].endswith("q.json"))
        self.assertEqual(f["bindings"]["state"], "missing")
        self.assertTrue(f["bindingsMeta"]["source"].endswith("b.json"))


class RefillDecideTest(unittest.TestCase):
    def test_priority_order_and_quota_full(self):
        out = decide([item("A"), item("B", 优先级=1)], target=1)
        self.assertEqual(out["gap"], 1)
        self.assertEqual(out["want"], 1)
        self.assertEqual(out["daily_left"], 50)
        self.assertEqual(out["recommend"], ["B"])
        self.assertEqual(out["pool_ids"], ["B", "A"])
        self.assertEqual(out["skipped"], [{"id": "A",
                                           "code": "refill_quota_full",
                                           "precheck_coded": [],
                                           "detail": {}}])

    def test_sort_tiebreak_created_then_id(self):
        out = decide([item("B", 创建时间="2026-12-20T01:00:00+08:00"),
                      item("A")], target=2)
        self.assertEqual(out["pool_ids"], ["A", "B"])
        self.assertEqual(out["recommend"], ["A", "B"])

    def test_kill_and_daily_cap_and_gap_zero(self):
        out = decide([item("A")], target=2, kill_on=True)
        self.assertEqual(out["want"], 0)
        self.assertEqual(out["skipped"][0]["code"], "refill_quota_full")
        out = decide([item("A")], target=5, daily_spawn_limit=3,
                     meta={"daily_spawn": {DAY: 2}})
        self.assertEqual((out["gap"], out["daily_left"], out["want"]),
                         (5, 1, 1))
        out = decide([item("A")], running=3, target=2)
        self.assertEqual((out["gap"], out["want"]), (0, 0))
        out = decide([item("A")], target=2, daily_spawn_limit=None)
        self.assertIsNone(out["daily_left"])
        self.assertEqual(out["recommend"], ["A"])

    def test_pending_paused_and_pool_statuses(self):
        out = decide([item("A", 待批准=True), item("P", 目标="种种"),
                      item("R", 状态="封驳返工"),
                      item("D", 状态="完成"), item("W", 状态="在跑")],
                     running=1, target=3)
        codes = {s["id"]: s["code"] for s in out["skipped"]}
        self.assertEqual(codes, {"A": "pending_approval", "P": "paused"})
        self.assertEqual(out["recommend"], ["R"])
        self.assertEqual(out["pool_ids"], ["A", "P", "R"])

    def test_claim_active_and_expired(self):
        live = item("A", 领取={"holder": "w1", "token_hash": "abc",
                               "expires_at": "2026-12-20T13:00:00+08:00"})
        out = decide([live])
        self.assertEqual(out["skipped"][0]["code"], "claim_active")
        self.assertEqual(out["skipped"][0]["detail"]["holder"], "w1")
        dead = item("A", 领取={"holder": "w1", "token_hash": "abc",
                               "expires_at": "2026-12-20T11:00:00+08:00"})
        self.assertEqual(decide([dead])["recommend"], ["A"])

    def test_family_quota_blocked(self):
        shared = ({"state": "missing"},
                  {"source": "/tmp/q.json", "error_type": "missing"},
                  None, None)
        out = decide([item("A", 负责家族="", 审查家族="",
                           负责通道="", 审查通道="")], shared=shared)
        skip = out["skipped"][0]
        self.assertEqual(skip["code"], "family_quota_blocked")
        self.assertEqual([c for c, _m in skip["precheck_coded"]],
                         ["family_missing", "channel_missing"])

    def test_dependency_unmet_and_met(self):
        out = decide([item("A", 依赖=["Z"])])
        self.assertEqual(out["skipped"][0]["code"], "dependency_unmet")
        self.assertEqual(out["skipped"][0]["detail"], {"unmet": ["Z"]})
        out = decide([item("A", 依赖=["Z"]), {"id": "Z", "状态": "完成"}])
        self.assertEqual(out["recommend"], ["A"])

    def test_lock_conflict_held_and_recommended(self):
        out = decide([item("A", 写锁=["scripts/x.py"]),
                      item("R", 状态="在跑", 写锁=["scripts"])],
                     running=1, target=3)
        skip = out["skipped"][0]
        self.assertEqual(skip["code"], "lock_conflict")
        self.assertEqual(skip["detail"]["clash"],
                         [("scripts/x.py", "scripts", "R", "在跑")])
        out = decide([item("A", 优先级=1, 写锁=["scripts/x.py"]),
                      item("B", 优先级=2, 写锁=["scripts/x.py"])],
                     target=2)
        self.assertEqual(out["recommend"], ["A"])
        self.assertEqual(out["skipped"][0]["code"], "lock_conflict")
        self.assertEqual(out["skipped"][0]["detail"]["clash"][0][3],
                         "已推荐")

    def test_review_capacity_full(self):
        out = decide([item("A"),
                      {"id": "T", "状态": "待审", "审查席": "xingbu"}],
                     running=1, target=3, review_capacity=1)
        skip = out["skipped"][0]
        self.assertEqual(skip["code"], "review_capacity_full")
        self.assertEqual(skip["detail"], {"reviewer": "xingbu",
                                          "capacity": 1, "load": 1})
        out = decide([item("A")], review_capacity=None)
        self.assertEqual(out["recommend"], ["A"])


class SkipDetailTest(unittest.TestCase):
    def test_dependency_and_lock(self):
        self.assertEqual(
            el._refill_skip_detail("dependency_unmet",
                                   {"unmet": ["Z", 7, "Y"]}, None),
            {"unmet": ["Z", "Y"]})
        self.assertEqual(
            el._refill_skip_detail("dependency_unmet", {}, None),
            {"unmet": []})
        self.assertEqual(
            el._refill_skip_detail(
                "lock_conflict", {},
                [["a", "b", "c", "在跑"], ["x"], "y", [1, 2, 3, 4]]),
            {"clash": [["a", "b", "c", "在跑"], ["1", "2", "3", "4"]]})
        self.assertEqual(
            el._refill_skip_detail("lock_conflict", {}, "nope"),
            {"clash": []})

    def test_review_capacity_and_other(self):
        self.assertEqual(
            el._refill_skip_detail(
                "review_capacity_full",
                {"reviewer": "xingbu", "capacity": 3.0, "load": 2}, None),
            {"reviewer": "xingbu", "capacity": 3, "load": 2})
        self.assertEqual(
            el._refill_skip_detail(
                "review_capacity_full",
                {"reviewer": 5, "capacity": "3"}, None),
            {"reviewer": "", "capacity": None, "load": 0})
        self.assertEqual(el._refill_skip_detail("paused", {"x": 1}, []),
                         {})


class SkipReasonTest(unittest.TestCase):
    def entry(self, code, **over):
        e = {"code": code, "precheck_coded": [], "detail": {}}
        e.update(over)
        return e

    def test_reason_override_and_simple_codes(self):
        self.assertEqual(
            el._refill_skip_reason(self.entry("paused", _reason="自定义")),
            "自定义")
        self.assertIn("待批准",
                      el._refill_skip_reason(self.entry("pending_approval")))
        self.assertIn("暂停项目",
                      el._refill_skip_reason(self.entry("paused")))
        self.assertIn("未入进行中监督批次", el._refill_skip_reason(
            self.entry("batch_not_registered")))
        self.assertIn("fail-closed",
                      el._refill_skip_reason(self.entry("fail_closed")))
        self.assertIn("名额已满",
                      el._refill_skip_reason(self.entry("unknown_code")))

    def test_detail_codes(self):
        self.assertIn("w1", el._refill_skip_reason(self.entry(
            "claim_active",
            detail={"holder": "w1", "expires_at": "13:00"})))
        self.assertEqual(el._refill_skip_reason(self.entry(
            "family_quota_blocked",
            precheck_coded=[("c1", "原因一"), ("c2", "原因二")])),
            "家族/额度预检阻塞：原因一；原因二")
        self.assertIn("Z、Y", el._refill_skip_reason(self.entry(
            "dependency_unmet", detail={"unmet": ["Z", "Y"]})))
        self.assertIn("scripts/x.py", el._refill_skip_reason(self.entry(
            "lock_conflict",
            detail={"clash": [("scripts/x.py", "scripts", "R", "在跑")]})))
        self.assertIn("xingbu", el._refill_skip_reason(self.entry(
            "review_capacity_full",
            detail={"reviewer": "xingbu", "capacity": 1, "load": 1})))

    def test_quota_full_dispatchable_variants(self):
        e = self.entry("refill_quota_full")
        self.assertIn("名额已满", el._refill_skip_reason(e))
        self.assertIn("kill switch", el._refill_skip_reason(
            e, kill_on=True, dispatchable=False))
        self.assertIn("单日 spawn 上限", el._refill_skip_reason(
            e, daily_left=0, dispatchable=False))
        self.assertIn("名额已满", el._refill_skip_reason(
            e, daily_left=5, dispatchable=False))


class DispatchableTest(unittest.TestCase):
    def plan(self):
        return {"recommend": ["A"], "skipped": [
            {"id": "B", "code": "refill_quota_full"},
            {"id": "C", "code": "paused"},
            {"id": "D", "code": "refill_quota_full"}]}

    def test_dispatchable_variants(self):
        self.assertEqual(
            el._dispatchable_from_refill(self.plan(), False, 5),
            ["A", "B", "D"])
        self.assertEqual(
            el._dispatchable_from_refill(self.plan(), False, None),
            ["A", "B", "D"])
        self.assertEqual(
            el._dispatchable_from_refill(self.plan(), True, 5), ["A"])
        self.assertEqual(
            el._dispatchable_from_refill(self.plan(), False, 0), ["A"])
        self.assertEqual(
            el._dispatchable_from_refill(self.plan(), False, -1), ["A"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
