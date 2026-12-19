#!/usr/bin/env python3
"""状态迁移判定簇特征化测试（外审修复13 第六刀，拆前先立测试网）。

锁定 execution_loop 状态迁移判定现行为：STATUSES/TRANSITIONS 常量、
暂停全拦与 adjudicate 关闭出口、终态、未知只许 adjudicate、非法迁移、
回执通过/封驳判定、Rust transition-check 包装（disabled/ok/rejected/
畸形与缺二进制 fail-closed）与 _transition_single_check disabled 回滚
路径。经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须
全绿）。不碰真账本：Rust 侧用临时假二进制，回执用临时文件。
跑法：python3 scripts/test_execution_loop_transition.py"""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

PLAIN = [["目标", "普通任务"], ["状态", "在跑"]]
PAUSED = [["目标", "种种开发"], ["状态", "在跑"]]


def _receipt_file(td, verdict, result="审查完毕", **extra):
    doc = {"schema": "console-receipt/v1", "verdict": verdict,
           "result": result}
    doc.update(extra)
    p = Path(td) / "receipt.json"
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return str(p)


class ConstantsCase(unittest.TestCase):
    def test_statuses_and_transitions(self):
        self.assertEqual(el.STATUSES,
                         ["待派", "在跑", "待审", "封驳返工", "完成",
                          "阻塞", "未知"])
        self.assertEqual(el.TRANSITIONS["待派"], {"在跑", "阻塞", "未知"})
        self.assertEqual(el.TRANSITIONS["完成"], set())
        self.assertEqual(el.TRANSITIONS["未知"], set())
        self.assertNotIn("在跑", el.TRANSITIONS["封驳返工"])
        self.assertNotIn("待审", el.TRANSITIONS["阻塞"])

    def test_timeout_constant(self):
        self.assertEqual(el.TRANSITION_RUST_TIMEOUT_SEC, 5)


class TransitionPausedCase(unittest.TestCase):
    def test_paused_keywords_and_variants(self):
        self.assertTrue(el._transition_paused(PAUSED))
        self.assertTrue(el._transition_paused([["x", "Second Chance"]]))
        self.assertTrue(el._transition_paused([["x", "ZHONGZHONG"]]))
        self.assertTrue(el._transition_paused([["種種", ""]]))  # 键名也扫+繁体归一
        self.assertTrue(el._transition_paused([["x", "ｓｅｃｏｎｄｃｈａｎｃｅ"]]))

    def test_not_paused(self):
        self.assertFalse(el._transition_paused(PLAIN))
        self.assertFalse(el._transition_paused([]))


class ReceiptVerdictOrNoneCase(unittest.TestCase):
    def test_valid_receipt_blob(self):
        with tempfile.TemporaryDirectory() as td:
            p = _receipt_file(td, "通过", result="pass")
            self.assertEqual(el._receipt_verdict_or_none(p), "通过 pass")

    def test_missing_or_malformed_none(self):
        self.assertIsNone(el._receipt_verdict_or_none(None))
        self.assertIsNone(el._receipt_verdict_or_none(""))
        self.assertIsNone(el._receipt_verdict_or_none("/nonexistent/r.json"))
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            self.assertIsNone(el._receipt_verdict_or_none(str(bad)))


class RejectReasonCase(unittest.TestCase):
    def reason(self, mode, frm, to, fields=PLAIN, verdict=None):
        r = el._transition_reject_reason(mode, frm, to, fields, verdict)
        return None if r is None else r[0]

    def test_invalid_mode_and_status(self):
        self.assertEqual(self.reason("bogus", "在跑", "待审"), "invalid_mode")
        self.assertEqual(self.reason("update-status", "乱态", "待审"),
                         "invalid_status")
        self.assertEqual(self.reason("update-status", "在跑", None),
                         "invalid_status")

    def test_paused_update_all_blocked(self):
        for to in ("待派", "在跑", "待审", "阻塞", "完成"):
            self.assertEqual(
                self.reason("update-status", "在跑", to, PAUSED, "通过"),
                "paused", to)

    def test_paused_adjudicate_exit_only_blocked_or_done_with_pass(self):
        # 关闭出口：adjudicate 限迁阻塞/完成 + 通过回执
        self.assertIsNone(self.reason("adjudicate", "未知", "阻塞",
                                      PAUSED, "通过"))
        self.assertIsNone(self.reason("adjudicate", "在跑", "完成",
                                      PAUSED, "通过"))
        # 出口无通过回执 → receipt_not_passed（不是 paused）
        self.assertEqual(self.reason("adjudicate", "未知", "阻塞", PAUSED),
                         "receipt_not_passed")
        self.assertEqual(
            self.reason("adjudicate", "未知", "完成", PAUSED, "封驳"),
            "receipt_not_passed")
        # adjudicate 迁待派/待审仍全拦
        self.assertEqual(
            self.reason("adjudicate", "未知", "待派", PAUSED, "通过"),
            "paused")
        self.assertEqual(
            self.reason("adjudicate", "未知", "待审", PAUSED, "通过"),
            "paused")

    def test_terminal(self):
        self.assertEqual(self.reason("update-status", "完成", "待派"),
                         "terminal")
        self.assertEqual(self.reason("adjudicate", "完成", "完成", PLAIN,
                                     "通过"), "terminal")

    def test_unknown_only_adjudicate(self):
        self.assertEqual(self.reason("update-status", "未知", "待派"),
                         "unknown_only_adjudicate")
        self.assertIsNone(self.reason("adjudicate", "未知", "待派"))
        self.assertIsNone(self.reason("adjudicate", "未知", "待审"))
        self.assertIsNone(self.reason("adjudicate", "未知", "阻塞"))

    def test_illegal_transition(self):
        self.assertEqual(self.reason("update-status", "待派", "完成", PLAIN,
                                     "通过"), "illegal_transition")
        self.assertEqual(self.reason("update-status", "封驳返工", "在跑"),
                         "illegal_transition")
        self.assertEqual(self.reason("update-status", "阻塞", "待审"),
                         "illegal_transition")
        self.assertIsNone(self.reason("update-status", "待派", "在跑"))
        self.assertIsNone(self.reason("update-status", "在跑", "待审"))
        self.assertIsNone(self.reason("update-status", "封驳返工", "待派"))

    def test_adjudicate_target_and_source(self):
        self.assertEqual(self.reason("adjudicate", "未知", "在跑"),
                         "adjudicate_target_invalid")
        self.assertEqual(self.reason("adjudicate", "未知", "封驳返工", PLAIN,
                                     "封驳"), "adjudicate_target_invalid")
        self.assertEqual(self.reason("adjudicate", "在跑", "待派"),
                         "adjudicate_only_from_unknown")
        # adjudicate 迁完成不要求 frm=未知，但要通过回执
        self.assertIsNone(self.reason("adjudicate", "待审", "完成", PLAIN,
                                      "通过"))

    def test_receipt_pass_required_for_done(self):
        self.assertIsNone(self.reason("update-status", "待审", "完成",
                                      PLAIN, "无条件通过"))
        for verdict in (None, "封驳", "有条件通过", "未通过", "暂缓通过"):
            self.assertEqual(
                self.reason("update-status", "待审", "完成", PLAIN, verdict),
                "receipt_not_passed", verdict)

    def test_receipt_reject_required_for_rework(self):
        self.assertIsNone(self.reason("update-status", "待审", "封驳返工",
                                      PLAIN, "封驳"))
        for verdict in (None, "通过", "有条件通过", "未封驳"):
            self.assertEqual(
                self.reason("update-status", "待审", "封驳返工", PLAIN,
                            verdict),
                "receipt_not_rejected", verdict)


class RustTransitionCheckCase(unittest.TestCase):
    def _fake_bin(self, td):
        p = Path(td) / "console-core"
        p.write_text(
            "#!/bin/sh\n"
            "cat > \"$FAKE_CAPTURE\"\n"
            "if [ \"$1\" != transition-check ] || [ \"$2\" != --stdin ]; then\n"
            "  echo '{\"ok\":false,\"code\":\"bad_args\"}'; exit 1; fi\n"
            "case \"$FAKE_TRANSITION_MODE\" in\n"
            "  ok) echo '{\"ok\":true}'; exit 0;;\n"
            "  rejected) echo '{\"ok\":false,\"code\":\"paused\","
            "\"error\":\"暂停全拦\"}'; exit 1;;\n"
            "  garbage) echo 'not json'; exit 0;;\n"
            "  no_ok) echo '{\"code\":\"x\"}'; exit 0;;\n"
            "  contradiction) echo '{\"ok\":true}'; exit 1;;\n"
            "esac\n", encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
        return str(p)

    def _run(self, td, mode, *args):
        capture = str(Path(td) / "capture.json")
        env = {"CONSOLE_CORE_BIN": self._fake_bin(td),
               "FAKE_TRANSITION_MODE": mode, "FAKE_CAPTURE": capture}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("TRANSITION_RUST_CHECK", None)
            out = el._rust_transition_check(*args)
        return out, capture

    def test_disabled(self):
        with mock.patch.dict(os.environ, {"TRANSITION_RUST_CHECK": "0"}):
            self.assertEqual(
                el._rust_transition_check("update-status", "在跑", "待审",
                                          PLAIN, None),
                ("disabled", None))

    def test_ok_and_payload_shape(self):
        with tempfile.TemporaryDirectory() as td:
            out, capture = self._run(td, "ok", "update-status", "在跑",
                                     "待审", PLAIN, None)
            self.assertEqual(out, ("ok", None))
            payload = json.loads(Path(capture).read_text(encoding="utf-8"))
            self.assertEqual(payload, {"mode": "update-status",
                                       "from": "在跑", "to": "待审",
                                       "fields": PLAIN,
                                       "receiptVerdict": None})

    def test_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            out, _ = self._run(td, "rejected", "update-status", "在跑",
                               "待审", PAUSED, None)
            self.assertEqual(out, ("rejected", ("paused", "暂停全拦")))

    def test_malformed_fail_closed(self):
        for mode in ("garbage", "no_ok", "contradiction"):
            with tempfile.TemporaryDirectory() as td:
                with self.assertRaises(ValueError) as cm:
                    self._run(td, mode, "update-status", "在跑", "待审",
                              PLAIN, None)
                self.assertIn("fail-closed", str(cm.exception), mode)
                self.assertIn("TRANSITION_RUST_CHECK=0",
                              str(cm.exception), mode)

    def test_missing_binary_fail_closed(self):
        env = {"CONSOLE_CORE_BIN": "/nonexistent/console-core-xyz"}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("TRANSITION_RUST_CHECK", None)
            with self.assertRaises(ValueError) as cm:
                el._rust_transition_check("update-status", "在跑", "待审",
                                          PLAIN, None)
        self.assertIn("二进制缺失", str(cm.exception))
        self.assertIn("fail-closed", str(cm.exception))


class SingleCheckCase(unittest.TestCase):
    def _item(self, **kw):
        base = {"id": "T-1", "状态": "在跑", "目标": "普通任务",
                "审查席": "刑部"}
        base.update(kw)
        return base

    def test_disabled_legal_returns_disabled(self):
        with mock.patch.dict(os.environ, {"TRANSITION_RUST_CHECK": "0"}):
            self.assertEqual(
                el._transition_single_check(self._item(), "T-1",
                                            "update-status", "待审", None),
                "disabled")

    def test_disabled_illegal_raises_with_code(self):
        with mock.patch.dict(os.environ, {"TRANSITION_RUST_CHECK": "0"}):
            with self.assertRaises(ValueError) as cm:
                el._transition_single_check(
                    self._item(状态="待派"), "T-1", "update-status",
                    "完成", None)
        self.assertIn("[illegal_transition]", str(cm.exception))
        self.assertIn("回滚纯 Python", str(cm.exception))

    def test_disabled_done_pass_receipt_ok_no_receipt_detail(self):
        with tempfile.TemporaryDirectory() as td:
            receipt = _receipt_file(td, "通过", task_id="T-1", seat="刑部")
            with mock.patch.dict(os.environ, {"TRANSITION_RUST_CHECK": "0"}):
                self.assertEqual(
                    el._transition_single_check(
                        self._item(状态="待审"), "T-1", "update-status",
                        "完成", receipt),
                    "disabled")
                with self.assertRaises(ValueError) as cm:
                    el._transition_single_check(
                        self._item(状态="待审"), "T-1", "update-status",
                        "完成", None)
            self.assertIn("[receipt_not_passed]", str(cm.exception))
            self.assertIn("Python 回执形态/绑定校验：无审查回执",
                          str(cm.exception))

    def test_disabled_paused_adjudicate_exit(self):
        item = self._item(状态="未知", 目标="种种开发")
        with tempfile.TemporaryDirectory() as td:
            receipt = _receipt_file(td, "通过")
            with mock.patch.dict(os.environ, {"TRANSITION_RUST_CHECK": "0"}):
                self.assertEqual(
                    el._transition_single_check(item, "T-1", "adjudicate",
                                                "阻塞", receipt),
                    "disabled")
                with self.assertRaises(ValueError) as cm:
                    el._transition_single_check(item, "T-1", "adjudicate",
                                                "阻塞", None)
                with self.assertRaises(ValueError) as cm2:
                    el._transition_single_check(item, "T-1",
                                                "update-status", "阻塞",
                                                receipt)
            self.assertIn("[receipt_not_passed]", str(cm.exception))
            self.assertIn("[paused]", str(cm2.exception))

    def test_note(self):
        self.assertEqual(el._transition_check_note("ok"),
                         "transition判定=rust单判定")
        self.assertIn("disabled", el._transition_check_note("disabled"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
