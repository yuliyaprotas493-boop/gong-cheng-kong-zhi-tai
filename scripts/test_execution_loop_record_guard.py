#!/usr/bin/env python3
"""record_guard 记录守卫簇特征化测试（外审修复19 第十二刀，拆前先立测试网）。

簇：find_item、INTERVENTION_KINDS、RECORD_FUTURE_TOLERANCE_SEC、
_record_item_or_refuse、_record_at_or_refuse、
_record_candidate_paused_refuse、_delivery_receipt_at。
依赖仅已切模块（helpers 的 fmt_time/is_paused/parse_time、receipt 的
_receipt_path）+stdlib，不读原文件可变全局、无账本写路径（只判不写：
find/守卫拒绝/回执 at 真读，record_delivery/record_intervention 写路径
留原文件）。find_item 一并切出后，批次门簇只剩可变全局
_BATCH_GATE_SELFTEST_BYPASS 一个不干净依赖（后续刀再处理）。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须全绿）。
夹具为内存 doc + 临时目录回执文件，不读生产账本、不靠 monkeypatch
簇内互调。
跑法：python3 scripts/test_execution_loop_record_guard.py"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

TZ8 = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 20, 4, 0, 0, tzinfo=TZ8)


def doc_of(*items):
    return {"commitments": list(items)}


class TestConstants(unittest.TestCase):
    def test_values(self):
        self.assertEqual(el.INTERVENTION_KINDS,
                         ("催办", "纠错", "改派", "补信息", "其他"))
        self.assertEqual(el.RECORD_FUTURE_TOLERANCE_SEC, 60)


class TestFindItem(unittest.TestCase):
    def test_hit_returns_same_object(self):
        a, b = {"id": "A"}, {"id": "B"}
        self.assertIs(el.find_item(doc_of(a, b), "B"), b)

    def test_miss_and_empty(self):
        self.assertIsNone(el.find_item(doc_of({"id": "A"}), "ZZ"))
        self.assertIsNone(el.find_item(doc_of(), "A"))

    def test_first_duplicate_wins(self):
        a1, a2 = {"id": "A", "n": 1}, {"id": "A", "n": 2}
        self.assertIs(el.find_item(doc_of(a1, a2), "A"), a1)

    def test_missing_commitments_key_raises(self):
        with self.assertRaises(KeyError):
            el.find_item({}, "A")


class TestRecordItemOrRefuse(unittest.TestCase):
    def test_hit(self):
        item = {"id": "A", "目标": "工程台维护"}
        self.assertIs(
            el._record_item_or_refuse(doc_of(item), "A", "record-delivery"),
            item)

    def test_missing_refused(self):
        with self.assertRaises(ValueError) as cm:
            el._record_item_or_refuse(doc_of(), "ZZ", "record-delivery")
        self.assertIn("拒绝 record-delivery：账本无此 id：ZZ，账本不变",
                      str(cm.exception))

    def test_paused_refused(self):
        item = {"id": "P1", "项目": "zhongzhong"}
        with self.assertRaises(ValueError) as cm:
            el._record_item_or_refuse(doc_of(item), "P1",
                                      "record-intervention")
        msg = str(cm.exception)
        self.assertIn("属暂停项目", msg)
        self.assertIn("账本不变", msg)


class TestRecordAtOrRefuse(unittest.TestCase):
    def test_parseable_past_and_now(self):
        at = el._record_at_or_refuse("2026-12-20T03:59:00+08:00",
                                     NOW, "A", "record-delivery")
        self.assertEqual(at, NOW - timedelta(minutes=1))
        self.assertEqual(
            el._record_at_or_refuse(el.fmt_time(NOW), NOW, "A", "cmd"),
            NOW)

    def test_naive_treated_as_plus8(self):
        at = el._record_at_or_refuse("2026-12-20T03:00:00",
                                     NOW, "A", "cmd")
        self.assertEqual(at, NOW - timedelta(hours=1))

    def test_exactly_tolerance_allowed(self):
        at = el._record_at_or_refuse(el.fmt_time(NOW + timedelta(seconds=60)),
                                     NOW, "A", "cmd")
        self.assertEqual(at, NOW + timedelta(seconds=60))

    def test_beyond_tolerance_refused(self):
        with self.assertRaises(ValueError) as cm:
            el._record_at_or_refuse(
                el.fmt_time(NOW + timedelta(seconds=61)), NOW, "A",
                "record-delivery")
        msg = str(cm.exception)
        self.assertIn("超 60 秒容差", msg)
        self.assertIn("账本不变", msg)

    def test_unparseable_refused(self):
        for raw in ("不是时刻", "", None):
            with self.assertRaises(ValueError) as cm:
                el._record_at_or_refuse(raw, NOW, "A", "record-delivery")
            self.assertIn("at 不可解析", str(cm.exception))


class TestRecordCandidatePausedRefuse(unittest.TestCase):
    def test_benign_passes_and_original_untouched(self):
        item = {"id": "A", "目标": "工程台维护"}
        el._record_candidate_paused_refuse(
            item, lambda c: c.update({"送达记录": [{"channel": "聊天"}]}),
            "送达登记", NOW, "A", "record-delivery")
        self.assertEqual(item, {"id": "A", "目标": "工程台维护"})

    def test_mutate_introducing_paused_refused(self):
        item = {"id": "A", "目标": "工程台维护"}
        with self.assertRaises(ValueError) as cm:
            el._record_candidate_paused_refuse(
                item, lambda c: c.update({"项目": "secondchance"}),
                "登记", NOW, "A", "record-intervention")
        self.assertIn("登记后将属暂停项目", str(cm.exception))

    def test_detail_introducing_paused_refused(self):
        # detail 进候选留痕后同查：借登记文本洗暂停标识亦拦
        item = {"id": "A", "目标": "工程台维护"}
        with self.assertRaises(ValueError):
            el._record_candidate_paused_refuse(
                item, lambda c: None, "zhongzhong 相关登记",
                NOW, "A", "record-delivery")

    def test_already_paused_refused_even_benign(self):
        item = {"id": "P1", "项目": "zhongzhong"}
        with self.assertRaises(ValueError):
            el._record_candidate_paused_refuse(
                item, lambda c: None, "登记", NOW, "P1", "record-delivery")


class TestDeliveryReceiptAt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ledger = self.dir / "commitments.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_receipt_registered(self):
        for item in ({}, {"审查回执": ""}, {"审查回执": "   "},
                     {"审查回执": None}):
            at, note = el._delivery_receipt_at(item, self.ledger)
            self.assertIsNone(at)
            self.assertEqual(note, "未登记审查回执，送达与回执时序未核")

    def test_unreadable_receipt(self):
        at, note = el._delivery_receipt_at(
            {"审查回执": "no-such-receipt-xyz.json"}, self.ledger)
        self.assertIsNone(at)
        self.assertEqual(note, "审查回执读不到，送达与回执时序未核")

    def test_absolute_receipt_with_at(self):
        p = self.dir / "receipt.json"
        p.write_text(json.dumps({"at": "2026-12-20T03:30:00+08:00"}),
                     encoding="utf-8")
        at, note = el._delivery_receipt_at({"审查回执": str(p)},
                                           self.ledger)
        self.assertEqual(at, NOW - timedelta(minutes=30))
        self.assertIn("已核送达不早于回执", note)

    def test_relative_receipt_resolved_via_ledger_dir(self):
        name = "receipt-only-in-ledger-dir-xyz.json"
        (self.dir / name).write_text(
            json.dumps({"at": "2026-12-20T03:00:00"}), encoding="utf-8")
        at, note = el._delivery_receipt_at({"审查回执": name}, self.ledger)
        self.assertEqual(at, NOW - timedelta(hours=1))

    def test_bad_json_and_non_dict(self):
        p = self.dir / "bad.json"
        p.write_text("not-json{", encoding="utf-8")
        at, note = el._delivery_receipt_at({"审查回执": str(p)},
                                           self.ledger)
        self.assertIsNone(at)
        self.assertEqual(note, "审查回执不可解析，送达与回执时序未核")
        p.write_text(json.dumps(["at"]), encoding="utf-8")
        at, note = el._delivery_receipt_at({"审查回执": str(p)},
                                           self.ledger)
        self.assertIsNone(at)
        self.assertEqual(note, "审查回执 at 缺失/不可解析，送达时序未核")

    def test_at_missing_or_unparseable(self):
        p = self.dir / "receipt.json"
        for payload in ({}, {"at": "不是时刻"}, {"at": None}):
            p.write_text(json.dumps(payload), encoding="utf-8")
            at, note = el._delivery_receipt_at({"审查回执": str(p)},
                                               self.ledger)
            self.assertIsNone(at)
            self.assertEqual(note,
                             "审查回执 at 缺失/不可解析，送达时序未核")


if __name__ == "__main__":
    unittest.main(verbosity=2)
