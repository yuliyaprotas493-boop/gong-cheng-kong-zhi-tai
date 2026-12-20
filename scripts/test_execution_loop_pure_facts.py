#!/usr/bin/env python3
"""pure_facts 纯事实簇特征化测试（外审修复23 第十六刀，拆前先立
测试网）。

簇：账本形状/指纹（LedgerCorrupt/empty_ledger/_ledger_fingerprint/
REQUIRED_FIELDS/REQUIRED_NONEMPTY）+ 自动入账席位映射
（AUTO_LEDGER_MARK/_FN_OWNER/_owner_for_fn）+ 技能目录白名单
（DEFAULT_SKILLS_DIR/_skills_dir_allowed）+ 学习扫描开关
（LEARNING_SCAN_TIMEOUT_SEC/_learning_scan_disabled）+ 自测任务
夹具（_good_task），共 13 名。依赖仅已切 helpers（_resolved）+
stdlib，无可变全局读写（常量只读、零重绑）、无账本写、无文件写、
无循环导入。批次门簇本刀仍避开：_BATCH_GATE_SELFTEST_BYPASS 被
_selftest 四处 global 重绑，纯切必漂移，留专项；reconcile 牵
read_ledger 文件锁/损坏备份写、其余大函数牵 mutate_ledger 账本写
或批次门，均不选，本簇为依赖干净者中净减最大。
经 execution_loop 入口导入，拆分前后同一口径（re-export 后仍须
全绿）。夹具为内存 dict，不读生产账本、不靠 monkeypatch（环境
变量用例直接改 os.environ 并恢复）。
跑法：python3 scripts/test_execution_loop_pure_facts.py"""
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import execution_loop as el  # noqa: E402


class LedgerShape(unittest.TestCase):
    def test_empty_ledger_shape_and_fingerprint(self):
        doc = el.empty_ledger()
        self.assertEqual(doc["schema"], "console-commitments/v1")
        self.assertEqual(doc["commitments"], [])
        self.assertEqual(doc["batches"], [])
        self.assertEqual(doc["meta"]["version"], 0)
        self.assertEqual(doc["meta"]["daily_spawn"], {})
        self.assertEqual(doc["meta"]["fingerprint"],
                         el._ledger_fingerprint(doc))
        self.assertEqual(len(doc["meta"]["fingerprint"]), 64)

    def test_empty_ledger_fresh_objects(self):
        a, b = el.empty_ledger(), el.empty_ledger()
        a["commitments"].append({"id": "x"})
        a["meta"]["daily_spawn"]["d"] = 1
        self.assertEqual(b["commitments"], [])
        self.assertEqual(b["meta"]["daily_spawn"], {})

    def test_fingerprint_deterministic_and_sensitive(self):
        doc = el.empty_ledger()
        self.assertEqual(el._ledger_fingerprint(doc),
                         el._ledger_fingerprint(dict(doc)))
        doc2 = el.empty_ledger()
        doc2["meta"]["version"] = 1
        self.assertNotEqual(el._ledger_fingerprint(doc),
                            el._ledger_fingerprint(doc2))
        doc3 = el.empty_ledger()
        doc3["commitments"] = [{"id": "P1"}]
        self.assertNotEqual(el._ledger_fingerprint(doc),
                            el._ledger_fingerprint(doc3))

    def test_fingerprint_conditional_keys(self):
        base = {"meta": {"version": 0, "daily_spawn": {}},
                "commitments": []}
        with_batches = dict(base, batches=[])
        self.assertNotEqual(el._ledger_fingerprint(base),
                            el._ledger_fingerprint(with_batches))
        with_compass = dict(base, compass_baseline={})
        self.assertNotEqual(el._ledger_fingerprint(base),
                            el._ledger_fingerprint(with_compass))
        # meta 缺失/None 按默认口径
        self.assertEqual(
            el._ledger_fingerprint({"commitments": []}),
            el._ledger_fingerprint(
                {"meta": None, "commitments": []}))

    def test_ledger_corrupt_exception(self):
        self.assertTrue(issubclass(el.LedgerCorrupt, Exception))
        with self.assertRaises(el.LedgerCorrupt):
            raise el.LedgerCorrupt("坏账本")

    def test_required_fields_exact(self):
        self.assertEqual(el.REQUIRED_FIELDS,
                         ["id", "目标", "授权来源", "根目标及版本",
                          "范围/保留项", "预算", "验收", "负责席",
                          "审查席", "状态", "下一动作", "巡检时间",
                          "证据路径", "创建时间", "更新时间"])
        self.assertEqual(el.REQUIRED_NONEMPTY,
                         ["id", "目标", "授权来源", "根目标及版本",
                          "范围/保留项", "预算", "验收", "负责席",
                          "审查席", "下一动作", "巡检时间"])
        self.assertTrue(set(el.REQUIRED_NONEMPTY)
                        <= set(el.REQUIRED_FIELDS))


class OwnerMapping(unittest.TestCase):
    def test_mark_and_table_exact(self):
        self.assertEqual(
            el.AUTO_LEDGER_MARK,
            "开路自动入账，待 prepare 双过/独审，勿重复派发")
        self.assertEqual(el._FN_OWNER["工部"], "工部一席")
        self.assertEqual(el._FN_OWNER["监督席"], "尚书")
        self.assertEqual(el._FN_OWNER["监督"], "尚书")
        self.assertEqual(len(el._FN_OWNER), 13)

    def test_owner_seats(self):
        self.assertEqual(el._owner_for_fn("工部"), "工部一席")
        self.assertEqual(el._owner_for_fn("工部", 2), "工部二席")
        self.assertEqual(el._owner_for_fn("兵部", 2), "兵部二席")
        self.assertEqual(el._owner_for_fn("中书", 2), "中书二席")
        self.assertEqual(el._owner_for_fn("中书", 1), "中书")
        self.assertEqual(el._owner_for_fn("刑部"), "刑部")
        self.assertEqual(el._owner_for_fn(" Muse "), "Muse")

    def test_owner_fallbacks(self):
        self.assertEqual(el._owner_for_fn("刑部独立审查"), "刑部")
        self.assertEqual(el._owner_for_fn("门下复核"), "门下")
        self.assertEqual(el._owner_for_fn("未知部门"), "未知部门")
        self.assertEqual(
            el._owner_for_fn(""),
            "未明标部门（开路自动入账默认值，待派活方补正）")
        self.assertEqual(el._owner_for_fn(None),
                         el._owner_for_fn(""))
        self.assertEqual(el._owner_for_fn("工部", "坏座位"), "工部一席")
        self.assertEqual(el._owner_for_fn("工部", None), "工部一席")


class SkillsDir(unittest.TestCase):
    def test_default_dir(self):
        self.assertEqual(
            el.DEFAULT_SKILLS_DIR,
            Path.home() / "workspace" / "custom-skills")

    def test_allowed_default(self):
        self.assertTrue(el._skills_dir_allowed(el.DEFAULT_SKILLS_DIR))
        self.assertTrue(el._skills_dir_allowed(
            str(el.DEFAULT_SKILLS_DIR)))

    def test_tmp_fixture_rules(self):
        self.assertTrue(el._skills_dir_allowed(
            "/tmp/fake-skills", "/tmp/fake-ledger/commitments.json"))
        self.assertFalse(el._skills_dir_allowed("/tmp/fake-skills"))
        self.assertFalse(el._skills_dir_allowed(
            "/tmp/fake-skills", "/home/someone/commitments.json"))
        self.assertFalse(el._skills_dir_allowed(
            "/etc/skills", "/tmp/fake-ledger/commitments.json"))


class LearningSwitch(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.pop("LEARNING_AUTO_SCAN", None)

    def tearDown(self):
        os.environ.pop("LEARNING_AUTO_SCAN", None)
        if self._saved is not None:
            os.environ["LEARNING_AUTO_SCAN"] = self._saved

    def test_timeout_constant(self):
        self.assertEqual(el.LEARNING_SCAN_TIMEOUT_SEC, 30)

    def test_disabled_flag_and_env(self):
        self.assertTrue(el._learning_scan_disabled(True))
        self.assertFalse(el._learning_scan_disabled(False))
        for v in ("0", "off", "false", "no", " OFF ", "False"):
            os.environ["LEARNING_AUTO_SCAN"] = v
            self.assertTrue(el._learning_scan_disabled(False), v)
        for v in ("1", "on", "true", ""):
            os.environ["LEARNING_AUTO_SCAN"] = v
            self.assertFalse(el._learning_scan_disabled(False), v)
        # flag 优先于 env 开
        os.environ["LEARNING_AUTO_SCAN"] = "1"
        self.assertTrue(el._learning_scan_disabled(True))


class GoodTask(unittest.TestCase):
    def test_good_task_content(self):
        text = el._good_task("2026-12-20")
        self.assertIn("# 任务书 — 自测", text)
        self.assertIn("额度已核: 2026-12-20", text)
        self.assertIn("## 验收回执", text)
        self.assertIn("MiniMax路1", text)
        self.assertIn("DeepSeek路2", text)
        self.assertEqual(text, el._good_task("2026-12-20"))
        other = el._good_task("2026-12-21")
        self.assertNotEqual(text, other)
        self.assertEqual(text.replace("2026-12-20", "D"),
                         other.replace("2026-12-21", "D"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
