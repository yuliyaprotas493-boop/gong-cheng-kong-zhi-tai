#!/usr/bin/env python3
"""回执判定簇特征化测试（外审修复10 第三刀，拆前先立测试网）。

锁定 execution_loop 回执形态/绑定/结论判定现行为：否定与条件词优先于
「通过」子串、暂缓类只阻通过不算封驳、否定封驳不误迁、英文 pass 词界、
全角归一、回执 schema/result 形态与 task/seat 绑定。经 execution_loop
入口导入，拆分前后同一口径（re-export 后仍须全绿）。
跑法：python3 scripts/test_execution_loop_receipt.py"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402


class VerdictTextCase(unittest.TestCase):
    def test_passes_plain(self):
        for blob in ("通过", "通過", "pass", "PASS", "ＰＡＳＳ",
                     "passed", "passes", "passing", "pass.", "结论：通过。"):
            self.assertTrue(el._verdict_passes(blob), blob)
            self.assertFalse(el._verdict_rejects(blob), blob)

    def test_pass_word_boundary(self):
        for blob in ("password", "compass", "passage", ""):
            self.assertFalse(el._verdict_passes(blob), blob)

    def test_negated_or_conditional_pass_never_passes(self):
        for blob in ("未通过", "不通过", "没通过", "不予通过", "尚未通过",
                     "有条件通过", "附条件通过", "conditional pass",
                     "not pass", "never pass"):
            self.assertFalse(el._verdict_passes(blob), blob)

    def test_rejects_plain(self):
        for blob in ("封驳", "不通过", "未通过", "fail", "reject",
                     "not pass"):
            self.assertTrue(el._verdict_rejects(blob), blob)
            self.assertFalse(el._verdict_passes(blob), blob)

    def test_deferred_blocks_pass_but_not_reject(self):
        for blob in ("暂缓通过", "延期", "待定", "pending", "deferred"):
            self.assertFalse(el._verdict_passes(blob), blob)
            self.assertFalse(el._verdict_rejects(blob), blob)

    def test_negated_reject_not_reject(self):
        for blob in ("未封驳", "尚未封驳", "not reject", "no fail"):
            self.assertFalse(el._verdict_rejects(blob), blob)
        # 现行为锁定：含「封驳」子串即阻通过，哪怕是否定封驳形
        self.assertFalse(el._verdict_passes("未封驳，通过"))

    def test_norm_fullwidth_and_case(self):
        self.assertEqual(el._verdict_norm("ＰＡＳＳ１２"), "pass12")
        self.assertEqual(el._verdict_norm(None), "")
        self.assertEqual(el._verdict_norm("通过"), "通过")

    def test_constants_shape(self):
        self.assertIn("有条件", el._VERDICT_PASS_BLOCKERS)
        self.assertIn("暂缓", el._VERDICT_PASS_BLOCKERS)
        self.assertNotIn("暂缓", el._VERDICT_REJECT_KEYWORDS)
        self.assertIn("未封驳", el._VERDICT_NEGATED_REJECT)
        self.assertEqual(el._SEAT_ALIASES["xingbu"], "刑部")


class ReceiptFileCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, doc):
        p = self.dir / name
        p.write_text(doc if isinstance(doc, str)
                     else json.dumps(doc, ensure_ascii=False),
                     encoding="utf-8")
        return str(p)

    def good(self, **extra):
        doc = {"schema": "console-receipt/v1", "result": "pass"}
        doc.update(extra)
        return self.write("r.json", doc)

    def test_receipt_path(self):
        p = self.good()
        self.assertEqual(el._receipt_path(p), Path(p))
        self.assertIsNone(el._receipt_path(str(self.dir / "missing.json")))
        self.assertIsNone(el._receipt_path("no/such/relative-xyz.json"))

    def test_validate_errors(self):
        self.assertEqual(el._validate_review_receipt(""), "无审查回执")
        self.assertEqual(el._validate_review_receipt(None), "无审查回执")
        self.assertIn("路径不存在",
                      el._validate_review_receipt(str(self.dir / "x.json")))
        self.assertIn("为空文件",
                      el._validate_review_receipt(self.write("e.json", "  ")))
        self.assertIn("坏 JSON",
                      el._validate_review_receipt(self.write("b.json", "{oops")))
        self.assertIn("非对象",
                      el._validate_review_receipt(self.write("l.json", "[1]")))
        self.assertIn("schema 不合格", el._validate_review_receipt(
            self.write("s.json", {"schema": "other", "result": "pass"})))
        self.assertIn("缺 result", el._validate_review_receipt(
            self.write("n.json", {"schema": "console-receipt/v1"})))
        self.assertIn("缺 result", el._validate_review_receipt(
            self.write("n2.json", {"schema": "console-receipt/v1",
                                   "result": "  "})))
        self.assertEqual(el._validate_review_receipt(self.good()), "")

    def test_binding_full_and_alias(self):
        p = self.good(task_id="T-1", seat="xingbu")
        err, note = el._receipt_binding(p, cid="T-1", reviewer="刑部")
        self.assertEqual(err, "")
        self.assertIn("回执绑定已核", note)
        self.assertIn("承诺id=T-1", note)
        self.assertIn("审查席=刑部", note)

    def test_binding_mismatch(self):
        p = self.good(task_id="T-1", seat="menxia")
        err, _ = el._receipt_binding(p, cid="T-2", reviewer="门下")
        self.assertIn("绑定不符", err)
        err, _ = el._receipt_binding(p, cid="T-1", reviewer="刑部")
        self.assertIn("绑定不符", err)

    def test_binding_unbound_marked_not_rejected(self):
        err, note = el._receipt_binding(self.good(), cid="T-1",
                                        reviewer="刑部")
        self.assertEqual(err, "")
        self.assertIn("未完全绑定", note)
        p = self.good(task_id="T-1")
        err, note = el._receipt_binding(p, cid="T-1", reviewer="刑部")
        self.assertEqual(err, "")
        self.assertIn("缺审查席绑定", note)

    def test_verdict_blob(self):
        p = self.good(verdict="通过", result="pass")
        self.assertEqual(el._receipt_verdict_blob(p), "通过 pass")
        p = self.write("v.json", {"schema": "console-receipt/v1",
                                   "result": "done"})
        self.assertEqual(el._receipt_verdict_blob(p), " done")

    def test_receipt_passes_and_rejects(self):
        p = self.good(task_id="T-1", seat="xingbu", verdict="通过")
        self.assertEqual(el._receipt_passes(p, "T-1", "刑部"), "")
        self.assertIn("未明示封驳", el._receipt_rejects(p, "T-1", "刑部"))

        p = self.good(task_id="T-1", seat="xingbu", verdict="封驳",
                      result="fail")
        self.assertEqual(el._receipt_rejects(p, "T-1", "刑部"), "")
        self.assertIn("结论非通过", el._receipt_passes(p, "T-1", "刑部"))

        p = self.good(verdict="有条件通过", result="conditional")
        self.assertIn("结论非通过", el._receipt_passes(p))
        self.assertIn("未明示封驳", el._receipt_rejects(p))

        self.assertEqual(el._receipt_passes(""), "无审查回执")
        self.assertEqual(el._receipt_rejects(""), "无审查回执")


if __name__ == "__main__":
    unittest.main(verbosity=2)
