#!/usr/bin/env python3
"""supervisor_alerts 监督报警簇特征化测试（外审修复22 第十五刀，
拆前先立测试网）。

簇：batch_supervisor_alerts（监督心跳覆盖判定唯一实现，reconcile
与 succession_probe 共用）+ _batches_of/find_batch/
_batch_member_conflicts + 常量 BATCH_STATUSES/
CHECK_FUTURE_TOLERANCE_SEC。依赖仅已切 helpers（fmt_time/
parse_time）/workers（HEARTBEAT_TTL_SEC/worker_state）/
record_guard（find_item）/quota（worker_ids_of）+
supervisor_liveness.assess_member，无可变全局读写、无账本写、
无文件写、无循环导入。批次门簇本刀仍避开：
_BATCH_GATE_SELFTEST_BYPASS 被 _selftest 四处 global 重绑，纯切
必漂移，留专项（本簇 _batches_of 虽被批次门函数调用，但经
re-export 同一对象，门函数本身不搬）。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须
全绿）。夹具为内存 dict，不读生产账本/workers、不靠 monkeypatch。
跑法：python3 scripts/test_execution_loop_supervisor_alerts.py"""
import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

NOW = datetime(2026, 12, 20, 4, 0, tzinfo=timezone(timedelta(hours=8)))
fmt = el.fmt_time


def item(**over):
    row = {"id": "P1", "登记id": "w1", "负责席": "工部一席",
           "审查席": "刑部", "状态": "在跑",
           "更新时间": fmt(NOW - timedelta(minutes=1))}
    row.update(over)
    return row


def batch(**over):
    row = {"batch_id": "B1", "状态": "进行中", "监督真id": "sup1",
           "尚书真id": "sh1", "太子真id": "tz1", "失联接替人": "succ1",
           "成员承诺ids": ["P1"],
           "心跳时间戳": fmt(NOW - timedelta(minutes=1)),
           "首次检查期限": fmt(NOW + timedelta(hours=1)),
           "逐路核验记录": [{"at": fmt(NOW - timedelta(minutes=1))}],
           "升级条件": "过期升级"}
    row.update(over)
    return row


def doc(items=None, batches=None):
    return {"commitments": [item()] if items is None else items,
            "batches": [batch()] if batches is None else batches}


WORKERS = {"sup1": {"id": "sup1",
                    "heartbeatAt": fmt(NOW - timedelta(minutes=1))}}


def types(d, workers=None):
    return [a["type"] for a in
            el.batch_supervisor_alerts(
                d, WORKERS if workers is None else workers, NOW)]


class BatchesOfFindBatch(unittest.TestCase):
    def test_batches_of_shapes(self):
        self.assertEqual(el._batches_of({}), [])
        self.assertEqual(el._batches_of({"batches": "x"}), [])
        self.assertEqual(el._batches_of(None), [])
        rows = [{"batch_id": "B1"}]
        self.assertIs(el._batches_of({"batches": rows}), rows)

    def test_find_batch(self):
        d = doc(batches=[batch(), "junk", batch(batch_id="B2")])
        self.assertEqual(el.find_batch(d, "B2")["batch_id"], "B2")
        self.assertIsNone(el.find_batch(d, "ZZ"))
        self.assertIsNone(el.find_batch({}, "B1"))

    def test_constants(self):
        self.assertEqual(el.BATCH_STATUSES,
                         ("进行中", "已收口", "监督中断"))
        self.assertEqual(el.CHECK_FUTURE_TOLERANCE_SEC, 60)


class MemberConflicts(unittest.TestCase):
    def test_conflict_by_each_id_kind(self):
        d = doc()
        for pid in ("w1", "P1", "工部一席", "刑部"):
            out = el._batch_member_conflicts(d, ["P1"], pid, "尚书")
            self.assertEqual(len(out), 1, pid)
            self.assertIn("兼任施工/审查", out[0])

    def test_no_conflict_and_absent_member_skipped(self):
        d = doc()
        self.assertEqual(
            el._batch_member_conflicts(d, ["P1", "PX"], "other", "太子"),
            [])


class SupervisorAlerts(unittest.TestCase):
    def test_healthy_no_alerts(self):
        self.assertEqual(types(doc()), [])

    def test_closed_batch_silent_and_illegal_and_malformed(self):
        self.assertEqual(types(doc(batches=[batch(状态="已收口")])), [])
        self.assertEqual(types(doc(batches=[batch(状态="乱")])),
                         ["批次状态非法"])
        self.assertEqual(types({"commitments": [], "batches": ["x"]}),
                         ["批次记录畸形"])

    def test_absent_member(self):
        self.assertEqual(types(doc(batches=[batch(成员承诺ids=["PX"])])),
                         ["批次成员不存在"])

    def test_suspected_stuck_member(self):
        d = doc(items=[item(更新时间=fmt(NOW - timedelta(hours=5)))])
        alerts = el.batch_supervisor_alerts(d, WORKERS, NOW)
        self.assertEqual([a["type"] for a in alerts], ["批次成员疑似卡死"])
        self.assertIn("心跳新鲜不救", alerts[0]["detail"])

    def test_three_party_unregistered_dup_conflict(self):
        self.assertEqual(
            types(doc(batches=[batch(尚书真id="", 太子真id="")])),
            ["批次三方未登记"])
        self.assertEqual(types(doc(batches=[batch(尚书真id="sup1")])),
                         ["批次三方同人"])
        self.assertEqual(types(doc(batches=[batch(尚书真id="w1")])),
                         ["批次三方兼任"])
        # 接替人占位串不参与同人判定
        self.assertEqual(
            types(doc(batches=[batch(失联接替人="待尚书另行登记",
                                     尚书真id="待尚书另行登记")])),
            [])

    def test_interrupt_and_heartbeat_expiry_boundary(self):
        self.assertEqual(types(doc(batches=[batch(状态="监督中断")])),
                         ["监督中断待恢复"])
        self.assertEqual(
            types(doc(batches=[batch(
                心跳时间戳=fmt(NOW - timedelta(minutes=11)))])),
            ["监督心跳过期"])
        self.assertEqual(
            types(doc(batches=[batch(
                心跳时间戳=fmt(NOW - timedelta(seconds=600)))])),
            [])

    def test_first_check_overdue_decoupled_from_heartbeat(self):
        over = {"首次检查期限": fmt(NOW - timedelta(minutes=1)),
                "逐路核验记录": []}
        alerts = el.batch_supervisor_alerts(
            doc(batches=[batch(**over)]), WORKERS, NOW)
        self.assertEqual([a["type"] for a in alerts],
                         ["监督首次检查逾期"])
        self.assertIn("有心跳无核验", alerts[0]["detail"])
        over["心跳时间戳"] = None
        alerts = el.batch_supervisor_alerts(
            doc(batches=[batch(**over)]), WORKERS, NOW)
        self.assertEqual([a["type"] for a in alerts],
                         ["监督首次检查逾期"])
        self.assertIn("无逐路核验记录/心跳", alerts[0]["detail"])

    def test_check_freshness_shapes(self):
        cases = [
            ([{"at": "junk"}], ["监督核验时刻不可解析"]),
            ([{"at": fmt(NOW + timedelta(seconds=3600))}],
             ["监督核验时刻在未来"]),
            ([{"at": fmt(NOW + timedelta(seconds=60))}], []),
            ([{"at": fmt(NOW - timedelta(seconds=601))}],
             ["监督核验过期"]),
            ([{"at": fmt(NOW - timedelta(seconds=600))}], []),
        ]
        for checks, want in cases:
            self.assertEqual(
                types(doc(batches=[batch(逐路核验记录=checks)])), want,
                checks)

    def test_supervisor_registration_states(self):
        self.assertEqual(types(doc(), {}), ["监督无登记"])
        self.assertEqual(
            types(doc(), {"sup1": {
                "id": "sup1",
                "heartbeatAt": fmt(NOW - timedelta(hours=1))}}),
            ["监督登记过期"])
        self.assertEqual(
            types(doc(), {"sup1": {"id": "sup1",
                                   "heartbeatAt": fmt(NOW),
                                   "finishedAt": fmt(NOW)}}),
            ["监督登记过期"])

    def test_input_not_mutated(self):
        d = doc(batches=[batch(状态="监督中断")])
        snapshot = copy.deepcopy(d)
        el.batch_supervisor_alerts(d, WORKERS, NOW)
        self.assertEqual(d, snapshot)


if __name__ == "__main__":
    unittest.main(verbosity=2)
