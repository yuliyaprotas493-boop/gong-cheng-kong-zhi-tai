#!/usr/bin/env python3
"""迁移收尾副作用簇特征化测试（外审修复26 第十九刀，拆前先立
测试网）。

簇：_append_jsonl + _learning_auto_scan + retire_relay_packets，
共 3 名，均由 update_status/adjudicate 迁移落盘后收尾调用。
按外审修复24/25 已裁定放宽口径最小放宽：牵子进程
（learning_loop scan）/JSONL 追加写/relay-state 投影文件写，
但不牵账本写/mutate_ledger、不牵批次门可变全局
_BATCH_GATE_SELFTEST_BYPASS；依赖仅已切 helpers（fmt_time/
_resolved）/pure_facts（LEARNING_SCAN_TIMEOUT_SEC/
_learning_scan_disabled）+ stdlib + 路径常量 HERE/REPO/
DEFAULT_LEDGER（新模块同目录按 __file__ 同式派生、值逐字
相等），无循环导入。批次门簇仍避开（_selftest 四处 global
重绑留专项）；adopt_legacy_ledger/mutate_ledger 直写账本
核心不切。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后
仍须全绿）。夹具写全在临时目录，不读生产账本、不靠
monkeypatch（环境开关用例直接改 os.environ 并恢复，同
pure_facts 先例）。学习扫描成功路径 1 例用显式临时 store：
候选只写该 store（propose_one 写 store/candidates.jsonl），
生产侧仅只读虚报册/receipts，形状断言、计数不断言具体值
以避生产数据依赖，草稿与 trace 全落临时 store。坏 store
两例均为既有文件，子进程在 learning_loop store_dir_of
校验处拒绝（「--store 不是目录」），不读生产数据：单失败
例锁报警回退父目录，双失败例另把父目录
learning-alarms.jsonl 预建为目录堵死回退写入，确定性构造
不依赖生产草稿数。（原文件下子路径例 exists() 为 False
不经校验、子进程先读生产虚报册/receipts 再在 propose
失败、绿依赖生产草稿>0，刑部 conditional 后已撤换为上述
确定性构造。）
跑法：python3 scripts/test_execution_loop_completion_hooks.py"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402

NOW = datetime(2026, 12, 20, 5, 0, 0, tzinfo=timezone.utc)
DISABLED = {"triggered": False, "disabled": True,
            "note": "学习扫描开关已关（--no-learning-scan/"
                    "LEARNING_AUTO_SCAN=0），未生成草稿"}
NOT_TRIGGERED = {"triggered": False,
                 "note": "非生产账本且未显式给 --learning-store，"
                         "不灌生产候选区（自测/演练隔离）"}


class CompletionHooks(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.ledger = self.dir / "commitments.json"
        self._saved_env = {k: os.environ.pop(k, None) for k in
                           ("LEARNING_AUTO_SCAN", "LEARNING_STORE")}

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    # ------------------------------------------------ _append_jsonl
    def test_append_jsonl_creates_parents_and_appends(self):
        p = self.dir / "a" / "b" / "rows.jsonl"
        self.assertIsNone(el._append_jsonl(p, {"名": "甲", "n": 1}))
        self.assertIsNone(el._append_jsonl(p, {"名": "乙", "n": 2}))
        lines = p.read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(x) for x in lines],
                         [{"名": "甲", "n": 1}, {"名": "乙", "n": 2}])
        self.assertIn("甲", lines[0])  # ensure_ascii=False 原字落盘

    def test_append_jsonl_preserves_existing(self):
        p = self.dir / "rows.jsonl"
        p.write_text('{"old": true}\n', encoding="utf-8")
        el._append_jsonl(p, {"new": 1})
        self.assertEqual(p.read_text(encoding="utf-8"),
                         '{"old": true}\n{"new": 1}\n')

    # ------------------------------------------- _learning_auto_scan
    def test_scan_flag_off_disabled(self):
        r = el._learning_auto_scan(self.ledger, "C1", "完成", NOW,
                                   flag_off=True)
        self.assertEqual(r, DISABLED)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_scan_env_off_disabled(self):
        os.environ["LEARNING_AUTO_SCAN"] = "off"
        r = el._learning_auto_scan(self.ledger, "C1", "完成", NOW)
        self.assertEqual(r, DISABLED)

    def test_scan_disabled_beats_explicit_store(self):
        store_file = self.dir / "store-is-file"
        store_file.write_text("x", encoding="utf-8")
        r = el._learning_auto_scan(self.ledger, "C1", "完成", NOW,
                                   store=str(store_file), flag_off=True)
        self.assertEqual(r, DISABLED)
        self.assertFalse((self.dir / "learning-alarms.jsonl").exists())

    def test_scan_non_prod_no_store_not_triggered(self):
        r = el._learning_auto_scan(self.ledger, "C1", "完成", NOW)
        self.assertEqual(r, NOT_TRIGGERED)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_scan_env_on_still_non_prod_gated(self):
        os.environ["LEARNING_AUTO_SCAN"] = "1"
        r = el._learning_auto_scan(self.ledger, "C1", "封驳返工", NOW)
        self.assertEqual(r, NOT_TRIGGERED)

    def test_scan_trigger_false_beats_store_and_prod(self):
        store = self.dir / "store"
        store.mkdir()
        r = el._learning_auto_scan(self.ledger, "C1", "完成", NOW,
                                   trigger=False, store=str(store))
        self.assertEqual(r, NOT_TRIGGERED)
        self.assertEqual(list(store.iterdir()), [])
        # 生产账本路径 + trigger=False 亦不触发（不写生产候选区）
        r2 = el._learning_auto_scan(el.DEFAULT_LEDGER, "C1", "完成",
                                    NOW, trigger=False)
        self.assertEqual(r2, NOT_TRIGGERED)

    def _scan_bad_store(self, store, **kw):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = el._learning_auto_scan(self.ledger, "C9", "完成", NOW,
                                       store=str(store), **kw)
        return r, err.getvalue()

    def test_scan_bad_store_file_alarm_fallback(self):
        store_file = self.dir / "store-is-file"
        store_file.write_text("x", encoding="utf-8")
        r, err = self._scan_bad_store(store_file)
        self.assertEqual(r["triggered"], True)
        self.assertEqual(r["ok"], False)
        self.assertIn("learning_loop scan exit", r["error"])
        self.assertEqual(r["note"], "迁移不阻断；草稿未生成，补跑 "
                                    "scan 后指纹去重不重复")
        # store 本身是文件：报警回退到 store 父目录
        alarm = self.dir / "learning-alarms.jsonl"
        self.assertEqual(r["alarm"], str(alarm))
        rows = [json.loads(x) for x in
                alarm.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["commitment"], "C9")
        self.assertEqual(rows[0]["to"], "完成")
        self.assertEqual(rows[0]["source"], "execution:C9→完成")
        self.assertEqual(rows[0]["store"], str(store_file))
        self.assertEqual(rows[0]["at"], el.fmt_time(NOW))
        self.assertEqual(rows[0]["ok"], False)
        self.assertIn("⚠ 学习扫描自", err)
        self.assertIn("C9→完成", err)

    def test_scan_bad_store_file_alarm_double_fail(self):
        # 确定性双失败：store 为既有文件，子进程在 store_dir_of
        # 校验处拒绝（不读生产虚报册/receipts、不依赖生产草稿
        # 数）；报警首写 store/learning-alarms.jsonl 因 store 是
        # 文件失败，回退父目录 learning-alarms.jsonl 预建为目录
        # 亦写不进，alarm=None。
        store_file = self.dir / "store-is-file"
        store_file.write_text("x", encoding="utf-8")
        (self.dir / "learning-alarms.jsonl").mkdir()
        r, err = self._scan_bad_store(store_file)
        self.assertEqual(r["triggered"], True)
        self.assertEqual(r["ok"], False)
        self.assertIn("--store 不是目录", r["error"])
        self.assertIsNone(r["alarm"])
        # alarm_write_error 只留 row 内部，不进返回 dict（现行为）
        self.assertNotIn("alarm_write_error", r)
        self.assertIn("写入失败见结果", err)
        self.assertTrue((self.dir / "learning-alarms.jsonl").is_dir())

    def test_scan_success_explicit_temp_store(self):
        # 成功路径：显式临时 store 时候选只写该 store，生产侧
        # 仅只读虚报册/receipts；形状断言，计数不断言具体值
        # （避生产数据依赖），写全在临时目录。
        store = self.dir / "store"
        store.mkdir()
        r = el._learning_auto_scan(self.ledger, "C10", "完成", NOW,
                                   store=str(store))
        self.assertEqual(r["triggered"], True)
        self.assertEqual(r["ok"], True)
        for k in ("created_pending", "duplicates", "skipped",
                  "malformed_receipts"):
            self.assertIsInstance(r[k], list)
        self.assertEqual(r["note"], "只产 pending 草稿，未自动落盘"
                                    "记忆/未自动审；独立审后吏部 "
                                    "routine 回填")
        trace = store / "learning-triggers.jsonl"
        self.assertEqual(r["trace"], str(trace))
        rows = [json.loads(x) for x in
                trace.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["at"], el.fmt_time(NOW))
        self.assertEqual(rows[0]["commitment"], "C10")
        self.assertEqual(rows[0]["to"], "完成")
        self.assertEqual(rows[0]["source"], "execution:C10→完成")
        self.assertEqual(rows[0]["store"], str(store))
        self.assertEqual(rows[0]["ok"], True)
        for k in ("created_pending", "duplicates", "skipped",
                  "malformed_receipts"):
            self.assertIsInstance(rows[0][k], list)

    def test_scan_env_store_triggers(self):
        store_file = self.dir / "env-store-is-file"
        store_file.write_text("x", encoding="utf-8")
        os.environ["LEARNING_STORE"] = str(store_file)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = el._learning_auto_scan(self.ledger, "C7", "完成", NOW)
        self.assertEqual(r["triggered"], True)
        self.assertEqual(r["ok"], False)
        alarm = self.dir / "learning-alarms.jsonl"
        rows = [json.loads(x) for x in
                alarm.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[0]["store"], str(store_file))
        self.assertEqual(rows[0]["commitment"], "C7")

    def test_scan_explicit_store_beats_env_store(self):
        env_file = self.dir / "env-store"
        env_file.write_text("x", encoding="utf-8")
        arg_file = self.dir / "arg-store"
        arg_file.write_text("x", encoding="utf-8")
        os.environ["LEARNING_STORE"] = str(env_file)
        r, _ = self._scan_bad_store(arg_file)
        self.assertEqual(r["ok"], False)
        alarm = self.dir / "learning-alarms.jsonl"
        rows = [json.loads(x) for x in
                alarm.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[0]["store"], str(arg_file))

    # ------------------------------------------ retire_relay_packets
    def _write_state(self, doc):
        p = self.dir / "relay-state.json"
        if isinstance(doc, str):
            p.write_text(doc, encoding="utf-8")
        else:
            p.write_text(json.dumps(doc, ensure_ascii=False),
                         encoding="utf-8")
        return p

    def test_retire_no_state_file(self):
        r = el.retire_relay_packets(self.ledger, "C1", NOW)
        self.assertEqual(r, {"retired": 0, "note": "无 relay-state 投影"})
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_retire_matching_unacked_only(self):
        doc = {"packets": {
            "p1": {"commitment_id": "C1"},
            "p2": {"commitment_id": "C1", "acked_at": "旧",
                   "acked_by": "旧人"},
            "p3": {"commitment_id": "C2"},
            "p4": "不是dict",
            "p5": {"commitment_id": "C1", "acked_at": ""},
        }, "其他": 1}
        p = self._write_state(doc)
        r = el.retire_relay_packets(self.ledger, "C1", NOW)
        self.assertEqual(r, {"retired": 2,
                             "note": "退役旧唤醒包投影 2 个"})
        out = json.loads(p.read_text(encoding="utf-8"))
        for k in ("p1", "p5"):
            self.assertEqual(out["packets"][k]["acked_at"],
                             el.fmt_time(NOW))
            self.assertEqual(
                out["packets"][k]["acked_by"],
                "execution_loop adjudicate 账本裁定关闭退役投影")
        self.assertEqual(out["packets"]["p2"],
                         {"commitment_id": "C1", "acked_at": "旧",
                          "acked_by": "旧人"})
        self.assertEqual(out["packets"]["p3"], {"commitment_id": "C2"})
        self.assertEqual(out["packets"]["p4"], "不是dict")
        self.assertEqual(out["其他"], 1)

    def test_retire_no_match_file_unchanged(self):
        p = self._write_state({"packets": {"p1": {"commitment_id": "C2"}}})
        before = p.read_bytes()
        r = el.retire_relay_packets(self.ledger, "C1", NOW)
        self.assertEqual(r, {"retired": 0,
                             "note": "退役旧唤醒包投影 0 个"})
        self.assertEqual(p.read_bytes(), before)

    def test_retire_corrupt_state_reported_not_silent(self):
        p = self._write_state("{坏json")
        before = p.read_bytes()
        r = el.retire_relay_packets(self.ledger, "C1", NOW)
        self.assertEqual(r["retired"], 0)
        self.assertTrue(r["note"].startswith("relay-state 退役失败（"))
        self.assertIn("投影不一致将由 reconcile 报警", r["note"])
        self.assertEqual(p.read_bytes(), before)

    def test_retire_bad_structure(self):
        for doc in ({"packets": [1, 2]}, ["列表"], {"无packets": 1}):
            p = self._write_state(doc)
            before = p.read_bytes()
            r = el.retire_relay_packets(self.ledger, "C1", NOW)
            self.assertEqual(r, {"retired": 0,
                                 "note": "relay-state 结构不对，未退役，"
                                         "待人工核"})
            self.assertEqual(p.read_bytes(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
