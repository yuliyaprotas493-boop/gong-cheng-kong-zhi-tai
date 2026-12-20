#!/usr/bin/env python3
"""context_compiler 关键句必进回归（蓝图四-4, 2026-12-20）。

① 吏部+backend/ 注入含 r0017 两关键串且 <=3072B
② 14 席位 x 代表文件注入全 <=3072B 且非空
③ 关键句整句不截断（每句是源规则 body 的连续子串）
④ 未映射席位/文件兜底明标
⑤ check 根文件 <=200 行仍过
另守: rules-compiled.json 未重编译（319 条, r0017 sha 不变）。
"""
import json
import pathlib
import re
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import context_compiler as cc  # noqa: E402

KEY_STRINGS = ("organization bindings 仍全空", "boundSeatCount=0")
# 14 席: Muse1 太子1 中书2 门下1 尚书1 吏户礼刑各1 兵工各2
SEATS14 = [("Muse", "src/App.tsx"), ("太子", "src/App.tsx"),
           ("中书", "backend/x.py"), ("中书", "scripts/x.py"),
           ("门下", "scripts/x.py"), ("尚书", "scripts/x.py"),
           ("吏部", "backend/x.py"), ("户部", "backend/x.py"),
           ("礼部", "backend/x.py"), ("刑部", "scripts/x.py"),
           ("兵部", "scripts/x.py"), ("兵部", "backend/x.py"),
           ("工部", "src/App.tsx"), ("工部", "scripts/x.py")]


def key_segment(out):
    """注入头部的关键句段文本（到下一个 ## 标题为止）。"""
    m = re.search(r"(?ms)^## 关键句.*?(?=^## |\Z)", out)
    return m.group(0) if m else ""


class KeySentences(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = json.loads(cc.RULES.read_text(encoding="utf-8"))
        cls.rules = cls.doc["rules"]

    def test_rules_not_recompiled(self):
        self.assertEqual(self.doc["count"], 319)
        r17 = [r for r in self.rules if r["id"] == "r0017"][0]
        self.assertEqual(r17["sha"], "7063aad8689d")

    def test_libu_backend_key_strings(self):  # ①
        out = cc.inject("吏部", "backend/x.py")
        self.assertLessEqual(len(out.encode()), 3072)
        seg = key_segment(out)
        self.assertTrue(seg, "关键句段缺失")
        self.assertLessEqual(len(seg.encode()),
                             int(cc.BUDGET * cc.KEY_CAP_RATIO))
        for s in KEY_STRINGS:
            self.assertIn(s, seg)

    def test_14_seats_budget_nonempty(self):  # ②
        self.assertEqual(len(SEATS14), 14)
        for seat, target in SEATS14:
            with self.subTest(seat=seat, target=target):
                out = cc.inject(seat, target)
                self.assertTrue(out.strip())
                self.assertLessEqual(len(out.encode()), 3072)

    def test_key_sentences_whole(self):  # ③
        by_id = {r["id"]: r for r in self.rules}
        for seat, target in SEATS14:
            seg = key_segment(cc.inject(seat, target))
            for rid, clause in re.findall(r"(?m)^- \[(r\d+)\] (.+)$", seg):
                self.assertIn(clause, by_id[rid]["body"],
                              f"{seat} {rid} 关键句被截断/改写: {clause}")

    def test_key_sentence_whole_or_absent_synthetic(self):  # ③ 合成
        clause = "boundSeatCount=0（org route 口径"
        rules = [{"id": "rX", "title": "组织方式",
                  "body": "填充文字。" * 300 + clause + "；后续文字。" * 50,
                  "tags": ["铁律", "吏部", "backend/"]}]
        out = cc.inject("吏部", "backend/x.py", budget=1000, rules=rules)
        self.assertLessEqual(len(out.encode()), 1000)
        self.assertIn(clause, key_segment(out))

    def test_unmapped_fallback_marked(self):  # ④
        out = cc.inject("不存在席", "nowhere/x.txt")
        self.assertIn("未映射", out)
        self.assertTrue(out.strip())
        self.assertLessEqual(len(out.encode()), 3072)
        # 席位未映射但文件已映射: 注入不空且明标席位未映射
        out2 = cc.inject("Muse", "src/App.tsx")
        self.assertIn("未映射席位", out2)
        self.assertLessEqual(len(out2.encode()), 3072)

    def test_check_root_cap(self):  # ⑤
        self.assertEqual(cc.main(["check"]), 0)
        lines = len((cc.ROOT / "AGENTS.md").read_text(
            encoding="utf-8").splitlines())
        self.assertLessEqual(lines, 200)

    def test_hard_cap_various_budgets(self):
        rules = [{"id": "rY", "title": "铁律", "body": "真通" * 2000,
                  "tags": ["铁律", "工部", "src/"]}]
        for budget in (256, 1000, 3072):
            out = cc.inject("工部", "src/App.tsx",
                            budget=budget, rules=rules)
            self.assertLessEqual(len(out.encode()), budget)
            self.assertTrue(out.strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
