#!/usr/bin/env python3
"""邮箱意见P2 条目16 行为断言：probe 不计分 / 未完成不计分 /
封驳无理由报错 / 超30分钟催活。只断言行为，不查关键字。"""
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sansheng
import score_ledger

ROOT = Path(__file__).resolve().parent.parent.parent


class TestScoreBehavior(unittest.TestCase):
    def test_probe_receipt_scores_zero(self):
        for r in ({"kind": "probe", "result": "done", "review": "pass",
                   "evidence": ["README.md"]},
                  {"kind": "receipt", "probe": True, "result": "done",
                   "review": "pass", "evidence": ["README.md"]},
                  # 刑部审条件1 变体：大小写/空格/probe 标记写法都排除
                  *({"kind": k, "result": "done", "review": "pass",
                     "evidence": ["README.md"]}
                    for k in ("Probe", "probe ", " PROBE", "探针 ",
                              "ｐｒｏｂｅ", "probe\u200b")),
                  *({"kind": "receipt", "probe": v, "result": "done",
                     "review": "pass", "evidence": ["README.md"]}
                    for v in ("true", " True ", "yes", 1, "1"))):
            points, _reason, flags, event = score_ledger.score_one(r, ROOT)
            self.assertEqual(points, 0)
            self.assertIn("probe_excluded", flags)
            self.assertEqual(event, "receipt:probe")

    def test_probe_cf_variants_score_zero(self):
        # 刑部复核维持条件：全部 Cf 类隐形字符夹 kind/probe 均 0 分
        cf = ("\u200b", "\u200c", "\u200d", "\u2060", "\u00ad",
              "\u180e", "\ufeff", "\u2064", "\u061c")
        cases = ([{"kind": "probe" + c, "result": "done", "review": "pass",
                   "evidence": ["README.md"]} for c in cf]
                 + [{"kind": "pro" + c + "be", "result": "done",
                     "review": "pass", "evidence": ["README.md"]} for c in cf]
                 + [{"kind": "receipt", "probe": "true" + c,
                     "result": "done", "review": "pass",
                     "evidence": ["README.md"]} for c in cf]
                 + [{"kind": "receipt", "probe": "tru" + c + "e",
                     "result": "done", "review": "pass",
                     "evidence": ["README.md"]} for c in cf])
        for r in cases:
            points, _reason, flags, event = score_ledger.score_one(r, ROOT)
            self.assertEqual(points, 0, r)
            self.assertIn("probe_excluded", flags, r)
            self.assertEqual(event, "receipt:probe", r)

    def test_gate_violation_normalized_variants(self):
        # 复核残余建议同修：空格/大写/Cf 写法的 gate_violation 不绕 -2
        for k in ("gate_violation", " gate_violation ", "GATE_VIOLATION",
                  "Gate_Violation", "gate_violation\u2060",
                  "gate\u200c_violation", "\ufeffgate_violation"):
            points, _reason, _flags, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, -2, k)
            self.assertEqual(event, "gate_violation", k)
        # 反向不过宽：相近真 kind 的 done 仍 +5
        for k in ("receipt", "receipt\u200c", "gate_violation_test",
                  "probe-test", "probes"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, k)

    def test_invisible_mn_lo_so_variants_blocked(self):
        # 邮箱意见P3：Mn/Lo/So 隐形字符夹 kind/probe 不得绕判分
        inv = ("\u034f", "\ufe0f", "\ufe00", "\u17b4", "\u180b",
               "\U000e0100", "\u3164", "\u115f", "\u1160", "\uffa0",
               "\u2800", "\ufffc", "\u2065", "\ufff0", "\x00", "\u2003")
        for c in inv:
            for r, pts, ev in (
                    ({"kind": "pro" + c + "be", "result": "done",
                      "review": "pass", "evidence": ["README.md"]},
                     0, "receipt:probe"),
                    ({"kind": "gate" + c + "_violation", "result": "done",
                      "review": "pass", "evidence": ["README.md"]},
                     -2, "gate_violation"),
                    ({"kind": "receipt", "probe": "tru" + c + "e",
                      "result": "done", "review": "pass",
                      "evidence": ["README.md"]}, 0, "receipt:probe")):
                points, _r, _f, event = score_ledger.score_one(r, ROOT)
                self.assertEqual((points, event), (pts, ev), repr(r))

    def test_unassigned_cn_variants_blocked(self):
        # 邮箱意见P4：Cn 未分配码位夹 kind/probe/gate 不得绕判分
        cn = ("\u0378", "\u038b", "\u0530", "\ufffe", "\uffff",
              "\U000e0002", "\U0010fffe")
        for c in cn:
            for r, pts, ev in (
                    ({"kind": "pro" + c + "be", "result": "done",
                      "review": "pass", "evidence": ["README.md"]},
                     0, "receipt:probe"),
                    ({"kind": "gate" + c + "_violation", "result": "done",
                      "review": "pass", "evidence": ["README.md"]},
                     -2, "gate_violation"),
                    ({"kind": "receipt", "probe": "tru" + c + "e",
                      "result": "done", "review": "pass",
                      "evidence": ["README.md"]}, 0, "receipt:probe")):
                points, _r, _f, event = score_ledger.score_one(r, ROOT)
                self.assertEqual((points, event), (pts, ev), repr(r))
        # Co 私用区不删：夹真 kind 不误判探针、真 done 仍 +5
        for k in ("receipt\ue000", "receipt\uf8ff", "回执\U000f0000"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_confusable_homoglyph_variants_blocked(self):
        # 邮箱意见P5：西里尔/希腊同形字冒充拉丁字母不得绕探针
        # 排除/罚分（亲测 probе 曾 +5）；整词折叠、只动副本。
        for r, pts, ev in (
                ({"kind": "prob\u0435", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "PROB\u0415", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "receipt", "probe": "tru\u0435",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "receipt", "probe": "\u0443es",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "g\u0430te_violation", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -2, "gate_violation"),
                ({"kind": "gate_violati\u03bfn", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -2, "gate_violation"),
                ({"kind": "patrol_time\u043eut", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -1, "patrol_timeout")):
            points, _r, _f, event = score_ledger.score_one(r, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(r))
        # 正向字段不折叠：同形字 done/pass 仍失败关闭，不给分
        for r, pts in (
                ({"kind": "receipt", "result": "don\u0435",
                  "review": "pass", "evidence": ["README.md"]}, 0),
                ({"kind": "receipt", "result": "done",
                  "review": "p\u0430ss", "evidence": ["README.md"]}, 3)):
            points, *_ = score_ledger.score_one(r, ROOT)
            self.assertEqual(points, pts, repr(r))
        # 不误伤：café/中文/emoji/正常西里尔词真 done 仍 +5
        for k in ("caf\u00e9", "回执\u2764\ufe0f", "\u043f\u0440\u0438\u0432\u0435\u0442", "probes"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_out_of_table_confusables_and_near_enum_guard(self):
        # 邮箱意见P6：表外同形字（亚美尼亚 օ/小体大写 ᴘ/修饰字母 ᵉ/
        # 切罗基 Ꮲ/科普特 ⲟ）+尾随外来字母不得绕探针排除/罚分；
        # 改前亲测 prօbe/ᴘrobe/gate_violatiօn/patrol_timeօut/probeօ/truօ 均 +5。
        for r, pts, ev in (
                ({"kind": "pr\u0585be", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "\u1d18robe", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "prob\u1d49", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "\u13a2robe", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "pr\u2c9fbe", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "probe\u0585", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "receipt", "probe": "tru\u0585",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "gate_violati\u0585n", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -2, "gate_violation"),
                ({"kind": "patrol_time\u0585ut", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -1, "patrol_timeout"),
                # P6 刑部审条件A：全同形字折叠精确匹配仍拦（锚点下限
                # 不得放行 ᴘʀᴏʙᴇ）
                ({"kind": "\u1d18\u0280\u1d0f\u0299\u1d07",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                # P6 刑部审条件B 改法一：拉丁扩展无 NFD 分解者
                # （ƥ U+01A5/ø U+00F8）算外来字母，不得绕
                ({"kind": "\u01a5robe", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "pr\u00f8be", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "gate_violati\u00f8n", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -2, "gate_violation")):
            points, _r, _f, event = score_ledger.score_one(r, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(r))
        # 不误伤：不命中枚举的带音标词（café/résumé）/CJK/ASCII 拼写变体/
        # 正常外文词真 done 仍 +5；P6 刑部审条件A：纯外文同长撞枚举
        # （а×14 撞 gate_violation 长、а×5/пробе 撞 probe 长）无 ASCII
        # 锚点不得误罚误判，按未知 kind 现行口径 +5
        for k in ("caf\u00e9", "r\u00e9sum\u00e9", "na\u00efve",
                  "probes", "prob", "gate_violationx", "prob\u63a2",
                  "\u56de\u6267", "\u043f\u0440\u0438\u0432\u0435\u0442",
                  "\u0430" * 14, "\u0430" * 5,
                  "\u043f\u0440\u043e\u0431\u0435"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))
        # 条件A：probe=нет（俄语「不」，同长撞 yes）不得判 yes
        points, *_ = score_ledger.score_one(
            {"kind": "receipt", "probe": "\u043d\u0435\u0442",
             "result": "done", "review": "pass",
             "evidence": ["README.md"]}, ROOT)
        self.assertEqual(points, 5, "probe=нет")

    def test_diacritic_and_over_half_foreign_impersonation_blocked(self):
        # 邮箱意见P7：①带音标拉丁 probé/próbe/组合形式/罚分枚举/
        # probe 标记 tru\u00e9/y\u00e9s 折叠副本精确命中不得绕（改前亲测
        # 均 +5）；②过半表外外来冒充 pr\u13a2\u13a2\u13a2（精确位2<半数）、
        # 单锚点 p\u13a2\u13a2\u13a2\u13a2、零锚点全切罗基、跨区段混写
        # \u13a2\u0440\u043e\u0431\u0435、gate 过半表外均拦。
        for r, pts, ev in (
                ({"kind": "prob\u00e9", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "pr\u00f3be", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "pro\u0301be", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "receipt", "probe": "tru\u00e9",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "receipt", "probe": "y\u00e9s",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "gate_viol\u00e1tion", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -2, "gate_violation"),
                ({"kind": "patrol_t\u00edmeout", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -1, "patrol_timeout"),
                ({"kind": "pr\u13a2\u13a2\u13a2", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                ({"kind": "p\u13a2\u13a2\u13a2\u13a2", "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 0, "receipt:probe"),
                # P8 码位修正: 原 \u13a2\u13d2\u13ab\u13cf\u13ac
                # 实为 ᎢᏒᎫᏏᎬ 非注释所称 ᏢᏒᏫᏏᎬ; 全稀有区段
                # 一刀切收窄后改真字形串断言仍拦
                ({"kind": "\u13e2\u13d2\u13eb\u13cf\u13ac",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u13a2\u0440\u043e\u0431\u0435",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "gate_viol" + "\u13a2" * 5, "result": "done",
                  "review": "pass", "evidence": ["README.md"]},
                 -2, "gate_violation")):
            points, _r, _f, event = score_ledger.score_one(r, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(r))
        # 不误伤正常外文/带音标词：café/résumé/naïve/hôtel/纯常用
        # 外文同长词/14 字纯西里尔真 done 仍 +5；折叠函数口径
        for k in ("caf\u00e9", "r\u00e9sum\u00e9", "na\u00efve",
                  "h\u00f4tel", "\u043f\u0440\u043e\u0431\u0435",
                  "\u043f\u0440\u0438\u0432\u0435\u0442" * 2 + "\u043f\u0440"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))
        # P7 返工（刑部首审条件1）：跨页分支收窄——希腊多调正常词
        # （跨 1F00/03xx 两页、5 字撞 probe 长）/西里尔补充/阿拉伯
        # 补充同文字多页形真 done 仍 +5（P8 脚本归属同口径）。
        # 纯常用跨脚本混写 exact0（рρσьε）P7 归残余 +5，P8 起
        # 跨脚本守卫改拦，断言移入 P8 测试。Ꮲробе/prᏢᏢᏢ 仍拦。
        for k in ("\u1f00\u03b3\u03bf\u03c1\u03ac",   # ἀγορά
                  "\u1f10\u03bb\u03c0\u03af\u03c2",   # ἐλπίς
                  "\u1f00\u03c1\u03b5\u03c4\u03ae",   # ἀρετή
                  "\u1f44\u03bd\u03bf\u03bc\u03b1",   # ὄνομα
                  "\u0525\u0440\u043e\u0431\u0435",   # 西里尔补充+主区
                  "\u0750\u0633\u0644\u0627\u0645"):  # 阿拉伯补充+主区
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))
        self.assertEqual(score_ledger._fold_diacritics("prob\u00e9"), "probe")
        self.assertEqual(score_ledger._fold_diacritics("caf\u00e9"), "cafe")
        self.assertEqual(score_ledger._fold_diacritics("pr\u00f8be"), "pr\u00f8be")

    def test_rare_script_true_words_and_cross_script_guard(self):
        # 邮箱意见P8：①全稀有区段同长撞枚举误拦收窄——单脚本真
        # 外来词逐位非全形近且不跨脚本放行（改前亲测 բարև/
        # ⲁⲃⲅⲇⲉ/probe=այո 均 0 误拦）；逐位字形全形近冒充
        # （切罗基/科普特/亚美尼亚/格鲁吉亚/西里尔/希腊字形
        # probe 串）仍拦。②纯常用跨脚本 exact0（рρσьε 改前 +5）
        # 跨脚本守卫改拦；同文字多页/单脚本真词/café/中文不误伤。
        for k in ("\u0562\u0561\u0580\u0587",        # բարև 亚美尼亚「你好」
                  "\u2c81\u2c83\u2c85\u2c87\u2c89",  # ⲁⲃⲅⲇⲉ 科普特字母序
                  "\u10e1\u10d0\u10ee\u10da\u10d8",  # სახლი 格鲁吉亚「家」
                  "\u1403\u14c4\u1483\u145e\u1466",  # ᐃᓄᒃᑎᑦ 加拿大音节
                  "\u16a6\u16b1\u16a2\u16d6\u16be",  # ᚦᚱᚢᛖᚾ 卢恩
                  "\ua4d0\ua4ea\ua4e3\ua4ec\ua4e1",  # ꓐꓪꓣꓬꓡ 傈僳
                  "\u03c0\u03c1\u03cc\u03b2\u03b1",  # πρόβα 希腊真词
                  "\u0570\u0561\u0574\u0561\u056c\u057d\u0561"
                  "\u0580\u0561\u0576\u0561\u056f\u0561\u0576",  # 14字亚美尼亚真词
                  "caf\u00e9", "\u56de\u6267",
                  "\u043f\u0440\u043e\u0431\u0435"):  # пробе
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))
        # probe=այո（亚美尼亚「是」3字撞 yes）不误判 yes
        points, *_ = score_ledger.score_one(
            {"kind": "receipt", "probe": "\u0561\u0575\u0578",
             "result": "done", "review": "pass",
             "evidence": ["README.md"]}, ROOT)
        self.assertEqual(points, 5, "probe=այո")
        for r, pts, ev in (
                # 逐位字形全形近冒充（单脚本亦拦）
                ({"kind": "\u13e2\u13d2\u13eb\u13cf\u13ac",  # ᏢᏒᏫᏏᎬ
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u2ca3\u2c85\u2c9f\u2c83\u2c89",  # ⲣⲅⲟⲃⲉ
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u0583\u0580\u0585\u0562\u0565",  # փրօբե
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u10de\u10e0\u10dd\u10d1\u10d4",  # პრობე
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u0440\u0433\u043e\u044c\u0435",  # ргоье
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u03c1\u03b3\u03bf\u03b2\u03b5",  # ργοβε
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                # 跨脚本混写 exact0（真词不跨脚本）
                ({"kind": "\u0440\u03c1\u03c3\u044c\u03b5",  # рρσьε
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u03c1\u0433\u043e\u044c\u0435",  # ρ+西里尔
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u0562\u0430\u0580\u0435\u0582",  # 亚美尼亚+西里尔
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                # P8 刑部审返工回归：小体大写缺 ᴜ 曾整串放行
                ({"kind": "receipt", "probe": "\u1d1b\u0280\u1d1c\u1d07",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, 0, "receipt:probe"),
                ({"kind": "\u1d18\u1d00\u1d1b\u0280\u1d0f\u029f"
                          "\ua731\u1d1b\u026a\u1d0d\u1d07\u1d0f"
                          "\u1d1c\u1d1b",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, -1, "patrol_timeout"),
                # gate/patrol exact0：跨脚本 14 字混写与小体大写
                # 全位形近（"_" 位外来字母通配）均拦
                ({"kind": "\u0430\u0431\u0432\u0433\u0434\u0435"
                          "\u0436\u03b1\u03b2\u03b3\u03b4\u03b5"
                          "\u03b6\u03b7",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, -2, "gate_violation"),
                ({"kind": "\u0262\u1d00\u1d1b\u1d07\u1d18\u1d20"
                          "\u026a\u1d0f\u029f\u1d00\u1d1b\u026a"
                          "\u1d0f\u0274",
                  "result": "done", "review": "pass",
                  "evidence": ["README.md"]}, -2, "gate_violation")):
            points, _r, _f, event = score_ledger.score_one(r, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(r))

    def test_p9_other_bucket_and_stroke_glyph_guard(self):
        # 邮箱意见P9：①other 桶内部多脚本混写 exact0（改前亲测
        # +5 绕过）按字符名脚本词细分改拦；单脚本真词（Javanese/
        # Yi 跨页/Bamum 跨页）与同脚本扩展区块混写（Arabic 扩展-B/
        # Myanmar 扩展，改前曾误拦 0）不误伤。②拉丁扩展/IPA
        # 划线钩转位字形 ƥɼɵƀɇ/ƭɼʉɛ（改前 +5）同形表收口。
        for k in ("\u1700\u1720\u1740\u1760\u1900",   # Tagalog/Hanunoo/Buhid/Tagbanwa/Limbu
                  "\u2c00\ua9b2\u1700\U00010428\ua000",  # Glagolitic/Javanese/Tagalog/Deseret/Yi
                  "\U00010300\U00010c80\u1950\u1a20\U00010000",  # OldItalic/OldHungarian/TaiLe/TaiTham/LinearB
                  "\ue000\ue100\ue200\ue300\ue400",   # 私用区跨页混写
                  "\u01a5\u027c\u0275\u0180\u0247"):  # ƥɼɵƀɇ ~probe
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (0, "receipt:probe"), repr(k))
        points, *_ = score_ledger.score_one(
            {"kind": "receipt", "probe": "\u01ad\u027c\u0289\u025b",  # ƭɼʉɛ ~true
             "result": "done", "review": "pass",
             "evidence": ["README.md"]}, ROOT)
        self.assertEqual(points, 0, "probe=ƭɼʉɛ")
        for k in ("\ua9b2\ua9a4\ua995\ua9ab\ua98f",   # ꦲꦤꦕꦫꦏ Javanese hanacaraka
                  "\ua000\ua010\ua040\ua080\ua0c0",   # Yi 跨页音节
                  "\U00016800\U00016810\U00016840\U00016880\U000168c0",  # Bamum 跨页
                  "\u0627\u0628\u0870\u0871\u062a",   # Arabic+扩展-B 同脚本
                  "\u1000\u1001\uaa60\uaa61\u1002"):  # Myanmar+扩展同脚本
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p10_turned_glyph_and_same_first_word_guard(self):
        # 邮箱意见P10：①IPA 转位/钩集成组 þɹɔɓɘ~probe、
        # probe=ʇɹʉɛ~true（改前 +5）同形表收口。②Meroitic
        # Hieroglyphic+Cursive 同首词混写、PUA 同页不同 16 块
        # 混写（改前 +5）_script_of 细分改拦；单脚本 Meroitic
        # 真词、P8/P9 锁死真词不误伤。PUA 同 16 块混写残余
        # 明标（无标准字形/脚本身份不可区分），仍 +5 锁现状。
        for k in ("\u00fe\u0279\u0254\u0253\u0258",   # þɹɔɓɘ ~probe
                  "\U00010980\U000109a0\U00010981\U000109a1\U00010982",  # Meroitic 两脚本混写
                  "\ue000\ue010\ue020\ue030\ue040"):  # PUA 同页不同16块
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (0, "receipt:probe"), repr(k))
        points, *_ = score_ledger.score_one(
            {"kind": "receipt", "probe": "\u0287\u0279\u0289\u025b",  # ʇɹʉɛ ~true
             "result": "done", "review": "pass",
             "evidence": ["README.md"]}, ROOT)
        self.assertEqual(points, 0, "probe=ʇɹʉɛ")
        for k in ("\U00010980\U00010981\U00010982\U00010983\U00010984",  # Meroitic Hieroglyphic 单脚本
                  "\U000109a0\U000109a1\U000109a2\U000109a3\U000109a4",  # Meroitic Cursive 单脚本
                  "\ue000\ue001\ue002\ue003\ue004",   # PUA 同16块残余锁现状
                  "\u0562\u0561\u0580\u0587",           # բարև
                  "\u043f\u0440\u043e\u0431\u0435",   # пробе
                  "caf\u00e9", "\ua9b2\ua9a4\ua995\ua9ab\ua98f"):  # café/ꦲꦤꦕꦫꦏ
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p11_multi_reading_ligature_click_and_first_word_guard(self):
        # 邮箱意见P11：①æ/ß 双义多读法折叠 þɹɔßɘ(ß=b)/
        # þɹɔɓæ(æ=e)/gate æ=a/patrol æ=a+e/probe=ʏɘß(ß=s)
        # (改前均 +5) 收口，单映射关不全双义。②连字多读法
        # ʧ/ʦ=t~true、ʘ=o/ǀ=l/ǃ=i 字形折叠收口；无基字母
        # 符号串 ʣʤʥʦʧ/ʔʕʖʘʬ/ǀǁǂǃǀ 不形似枚举、与 IPA/
        # Khoisan 真串不可区分，残余明标仍 +5 锁现状。
        # ③同首词全量排查无新增两词组：已入表 OLD/TAI/
        # LINEAR/INSCRIPTIONAL/NEW 混写 0、单脚本 +5；
        # MATHEMATICAL/FULLWIDTH NFKC 先行已 0。真词不误伤。
        for k, pts, ev in (
                ("\u00fe\u0279\u0254\u00df\u0258", 0, "receipt:probe"),  # þɹɔßɘ
                ("\u00fe\u0279\u0254\u0253\u00e6", 0, "receipt:probe"),  # þɹɔɓæ
                ("\u0262\u00e6\u0287\u0258\u00fe\u028b\u026a\u0254"
                 "\u029f\u00e6\u0287\u026a\u0254\u014b", -2, "gate_violation"),  # æ=a
                ("\u00fe\u00e6\u0287\u0279\u0254\u029f\u00fe\u0287"
                 "\u026a\u0271\u00e6\u0254\u0289\u0287", -1, "patrol_timeout"),  # æ=a+e
                ("\u00fe\u0279\u0298\u0253\u0258", 0, "receipt:probe"),  # þɹʘɓɘ ʘ=o
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u026a\u0254"
                 "\u01c0\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),  # ǀ=l
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u01c3\u0254"
                 "\u029f\u0250\u0287\u01c3\u0254\u014b", -2, "gate_violation"),  # ǃ=i
                ("\U00010300\U00010c80\U00010350\U000103a0\U00010c00",
                 0, "receipt:probe"),  # OLD 五脚本混写
                ("\u1950\u1a20\uaa80\u1951\u1a21", 0, "receipt:probe"),  # TAI 三脚本混写
                ("\U00010600\U00010000\U00010601\U00010001\U00010602",
                 0, "receipt:probe"),  # LINEAR A/B 混写
                ("\U00010b40\U00010b60\U00010b41\U00010b61\U00010b42",
                 0, "receipt:probe"),  # INSCRIPTIONAL 两脚本混写
                ("\u1980\u1950\u1981\u1951\u1982", 0, "receipt:probe"),  # NEW TAI/TAI LE
                ("\U0001d429\U0001d42b\U0001d428\U0001d41b\U0001d41e",
                 0, "receipt:probe"),  # MATHEMATICAL NFKC
                ("\uff50\uff52\uff4f\uff42\uff45", 0, "receipt:probe")):  # FULLWIDTH NFKC
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for v in ("\u028f\u0258\u00df",        # ʏɘß ß=s ~yes
                  "\u02a7\u0279\u0289\u025b",  # ʧɹʉɛ ʧ=t ~true
                  "\u02a6\u0279\u0289\u025b"):  # ʦɹʉɛ ʦ=t ~true
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": v, "result": "done",
                 "review": "pass", "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(v))
        self.assertEqual(score_ledger._fold_confusables(
            "\u02a3\u02a4\u02a5\u02a6\u02a7"), "dzdzdztsts")  # 连字展开
        for k in ("stra\u00dfe", "wei\u00df", "encyclop\u00e6dia",
                  "\u00e6ther", "s\u00e6son",          # æ/ß 真词
                  "\u01c3Kung", "\u01c0Xam", "\u01c1Gana",  # Khoisan 真词
                  "\u0294a\u0294a\u0294", "t\u0283a\u0294a",  # IPA 真串
                  "\u01c9ubav", "\u0153uvre",        # 连字真词
                  "\u02a3\u02a4\u02a5\u02a6\u02a7",  # 连字原串残余锁现状
                  "\u0294\u0295\u0296\u0298\u02ac",  # 喉塞原串残余锁现状
                  "\u01c0\u01c1\u01c2\u01c3\u01c0",  # 咂嘴原串残余锁现状
                  "\U00010300\U00010301\U00010302\U00010303\U00010304",
                  "\u1950\u1951\u1952\u1953\u1954",
                  "\U00010600\U00010601\U00010602\U00010603\U00010604",
                  "\u1980\u1981\u1982\u1983\u1984"):  # 单脚本真串
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p12_stroke_and_small_cap_turned_guard(self):
        # 邮箱意见P12 (P11 刑部残余1): 常用划线集 łŧǥⱥⱦđĸ
        # + ᴁ/ᴂ 双义 a/e + 小体大写转位集 ᴉᵽꝑ 等入表
        # 双端同步; 改前形近串全 +5 放行 (P12 改前探针),
        # 真词整串不命中枚举仍 +5。枚举无 d/k/c/f/q/w/z/h
        # 位者 (đĸᴆᶑꝁꝅꞓꞙꝗⱳᴣⱨ) 以 fold 断言锁。
        for k, pts, ev in (
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u0142\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0167\u0258\u00fe\u028b\u026a\u0254\u029f\u0250\u0167\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u00fe\u0250\u0167\u0279\u0254\u0142\u00fe\u0167\u026a\u0271\u0258\u0254\u0289\u0167", -1, "patrol_timeout"),
                ("\u01e5\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u2c65\u0287\u0258\u00fe\u028b\u026a\u0254\u029f\u2c65\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u00fe\u0250\u2c66\u0279\u0254\u029f\u00fe\u2c66\u026a\u0271\u0258\u0254\u0289\u2c66", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u0141\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u1d01\u0287\u0258\u00fe\u028b\u026a\u0254\u029f\u1d01\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u1d01\u00fe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u00fe\u1d02\u0287\u0279\u0254\u029f\u00fe\u0287\u026a\u0271\u1d02\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u00fe\u0279\u0254\u0253\u1d01", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u1d09\u0254\u029f\u0250\u0287\u1d09\u0254\u014b", -2, "gate_violation"),
                ("\u1d7d\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\ua751\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\ua765\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\u00fe\u0279\u0254\u1d03\u0258", 0, "receipt:probe"),
                ("\u00fe\u0279\u0254\u0253\u1d08", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u1d0c\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u1d0e", -2, "gate_violation"),
                ("\u00fe\u0279\u1d10\u0253\u0258", 0, "receipt:probe"),
                ("\u00fe\u0279\u01ff\u0253\u0258", 0, "receipt:probe"),
                ("\u00fe\u1d19\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\u1d77\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u1d7b\u0254\u029f\u0250\u0287\u1d7b\u0254\u014b", -2, "gate_violation"),
                ("\u00fe\u0279\u1d14\u0253\u0258", 0, "receipt:probe"),
                ("\u00fe\u0279\u0254\u0253\u1d14", 0, "receipt:probe"),
                ("\u00fe\u0279\u1d15\u0253\u0258", 0, "receipt:probe"),
                ):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for v in ("\u0287\u0279\u1d7e\u025b", "\u0287\u0279\ua7b9\u025b", "\u0287\u0279\u1d15\u025b"):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": v, "result": "done",
                 "review": "pass", "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(v))
        self.assertEqual(score_ledger._fold_confusables(
            "\u0111\u0138\u1d06\u1d91\ua741\ua745\ua793\ua799\ua757\u2c73\u1d23\u2c68"), "dkddkkcfqwzh")
        self.assertEqual(score_ledger._CONFUSABLE_MULTI["\u1d01"], ("a", "e"))
        self.assertEqual(score_ledger._CONFUSABLE_MULTI["\u1d02"], ("a", "e"))
        for k in (
                "\u0142\u00f3d\u017a",
                "\u0141\u00f3d\u017a",
                "ma\u0142pa",
                "\u017c\u00f3\u0142ty",
                "s\u0142owo",
                "\u0111akovo",
                "\u0111i",
                "\u0138alaallit",
                "\u0167",
                "\u01e5",
                "\u2c65",
                "\u1d09\u1d09\u1d09",
                "\u1d7d\u1d7d\u1d7d",
                "\ua751\ua751\ua751",
                "stra\u00dfe",
                "caf\u00e9",
                "\u00feing",
                "\u01c3Kung",
                "\u0153uvre",
                "\u0562\u0561\u0580\u0587",
                "\u03c0\u03c1\u03cc\u03b2\u03b1",
                "\u043f\u0440\u043e\u0431\u0435",
                "\u56de\u6267",
                "\u65e5\u672c\u8a9e\u30c6\u30b9\u30c8",
                ):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p13_medieval_insular_stroke_guard(self):
        # 邮箱意见P13 (P12 刑部残余1): 中世纪/岛体/斜划线集
        # ⱱꞵꟺꟼꟾꝏꞷꞃꞅꞇꝇꝉꝋꝍꞡꞥꞧꞩꟁꟊꟗꟙꟑ 入表双端同步;
        # 改前形近串全 +5 放行 (P13 改前探针), 大写靠 norm
        # lower; 枚举无位 ꝺꟃꟈꟶ 以 fold 锁; 真词仍 +5。
        for k, pts, ev in (
                ("\u0262\u0250\u0287\u0258\u00fe\u2c71\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u00fe\u0279\u0254\ua7b5\u0258", 0, "receipt:probe"),
                ("\u00fe\u0250\u0287\u0279\u0254\u029f\u00fe\u0287\u026a\ua7fa\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\ua7fc\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\ua7fe\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u00fe\u0279\ua74f\u0253\u0258", 0, "receipt:probe"),
                ("\u00fe\u0250\u0287\u0279\ua7b7\u029f\u00fe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u00fe\ua783\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\ua787\u0258\u00fe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\ua747\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u00fe\u0250\u0287\u0279\u0254\ua749\u00fe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u00fe\u0279\ua74b\u0253\u0258", 0, "receipt:probe"),
                ("\u00fe\u0250\u0287\u0279\u0254\u029f\u00fe\u0287\u026a\u0271\u0258\ua74d\u0289\u0287", -1, "patrol_timeout"),
                ("\ua7a1\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\ua7a5", -2, "gate_violation"),
                ("\u00fe\u0250\u0287\ua7a7\u0254\u029f\u00fe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u00fe\u0279\ua7c1\u0253\u0258", 0, "receipt:probe"),
                ("\ua7d1\u0250\u0287\u0258\u00fe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u00fe\u0279\u0254\ua7b4\u0258", 0, "receipt:probe"),
                ("\ua7a0\u0250\ua786\u0258\u00fe\u2c71\ua7fe\ua74f\ua746\u0250\ua787\ua7fe\ua7b7\ua7a4", -2, "gate_violation"),
                ("\ua7fc\u0250\ua787\ua7a7\ua74b\ua749\u00fe\ua787\ua7fe\ua7fa\u0258\ua74d\u0289\ua787", -1, "patrol_timeout"),
                ("\ua7fc\ua783\ua7c1\ua7b5\u0258", 0, "receipt:probe"),
                ):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for c in ("\ua785", "\ua7a9", "\ua7ca", "\ua7d7", "\ua7d9", "\ua784"):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": "\u028f\u0258" + c,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(c))
        self.assertEqual(score_ledger._fold_confusables(
            "\ua77a\ua7c3\ua7c8\ua7f6"), "dwdh")
        for k in ("\u0142\u00f3d\u017a", "\u0141\u00f3d\u017a",
                  "ma\u0142pa", "\u0111akovo", "stra\u00dfe",
                  "caf\u00e9", "\u00feing", "\u01c3Kung",
                  "\u0153uvre", "\u017c\u00f3\u0142ty",
                  "s\u0142owo", "\u0111i"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p14_flourish_blackletter_midtilde_guard(self):
        # 邮箱意见P14 (P13 刑部残余1): 花饰/尾饰/黑体/中划线/
        # 侧位集 38 字入表双端同步; 改前形近串全 +5 放行
        # (P14 改前探针), 大写靠 norm lower; 真词仍 +5。
        for k, pts, ev in (
                ("\ua753\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\ua755\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\u1d71\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\ua75b\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\uab45\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\uab47\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\uab49\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\uab4b\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\ua75f\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\ua769\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u2c74\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u0254\ua797\u0258", 0, "receipt:probe"),
                ("\xfe\u0279\u0254\u1d6c\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\ua791", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\uab3b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u1d70", -2, "gate_violation"),
                ("\xfe\u0279\u0254\u0253\uab33", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\uab34\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u0254\u0253\u2c78", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\uab3a\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u1d6f\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\uab3d\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\uab3e\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\uab3f\u0253\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u2c7a\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u1d11\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u1d12\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\uab62\u0253\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\uab63\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\uab4e\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\uab52\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u2c61\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u1d75\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\ua76b\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u1d79\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\ua752\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\ua75a\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\xfe\ua75e\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u0254\ua796\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\ua790", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u2c60\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\ua77d\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\ua76a\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u1d79\u0250\ua76b\uab34\xfe\ua75f\ua7fe\uab3d\u2c61\u0250\u1d75\ua7fe\uab3e\ua791", -2, "gate_violation"),
                ("\ua753\u0250\ua76b\uab45\uab3f\u2c61\xfe\ua76b\ua7fe\uab3a\uab33\uab62\uab4e\u1d75", -1, "patrol_timeout"),
                ("\u1d71\uab4b\uab63\ua797\u2c78", 0, "receipt:probe"),
                ):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ("\uab5a\u0258\u00df", "\u028f\u0258\u1d74",
                   "\u028f\u0258\ua76d", "\u028f\u0258\ua76c",
                   "\uab5a\uab33\ua76d"):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        self.assertEqual(score_ledger._fold_confusables(
            "\ua753\ua755\ua75b\ua75f\ua769\ua797\ua791\uab33\uab34\uab3a\uab3b\uab3d\uab3e\uab3f\uab45\uab47\uab49\uab4b\uab4e\uab52\uab5a\u2c61\u2c74\u2c78\u2c7a\u1d11\u1d12\u1d6c\u1d6f\u1d70\u1d71\u1d74\u1d75\u1d79\ua76b\ua76d\uab62\uab63"),
            "pprvvbneemnooorrrruuylveooobmnpstgtsoo")
        for k in ("\u0142\u00f3d\u017a", "\u0141\u00f3d\u017a",
                  "ma\u0142pa", "\u0111akovo", "stra\u00dfe",
                  "caf\u00e9", "\u00feing", "\u01c3Kung",
                  "\u0153uvre", "\u017c\u00f3\u0142ty",
                  "s\u0142owo", "\u0111i"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p15_blackletter_hooktail_double_reading_guard(self):
        # 邮箱意见P15 (P14 刑部残余1): 44 字收口——41 入表双端
        # 同步、ᵔ 经 NFKC 折 ᴖ 覆盖、ẚ/ŀ/Ŀ 预映射+删展开尾符
        # ʾ/· (拼写形 aʾ/Aʾ/l· 同关)、双读法 ꭈꝡꭀꭡ 入多读法
        # 表两读法全关; 改前形近串全 +5 (P15 改前探针), 大写靠
        # norm lower; paral·lel/łódź 等真词仍 +5。
        for k, pts, ev in (
                ("\xfe\u0279\u0254\u0253\uab32", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u1d92\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u0254\u0253\uab61", 0, "receipt:probe"),
                ("\u0262\uab30\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\uab31\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\uab64\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u1d8f\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\uab36\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u1d83\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\uab37\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\uab38\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\uab39\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u1d85\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\ua78e\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\uab3c", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u1d87", -2, "gate_violation"),
                ("\xfe\uab46\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\uab48\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\uab4c\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u1d89\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\uab68\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0279\u1d16\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\u1d17\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\uab40\u0253\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u2c77\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\uab4f\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u1d1d\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\u1d8c\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u1efd\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\ua761\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u0254\u1d80\u0258", 0, "receipt:probe"),
                ("\u1d88\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u1d86\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u1d1f\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u1d96\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\ua7bd\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\u1d54\u0253\u0258", 0, "receipt:probe"),
                ("\u0262\u1e9a\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u0140\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u013f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262a\u02be\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262A\u02be\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254l\xb7\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("gate_viol\xb7ation", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u1efc\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\ua760\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\ua7bc\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\u0254\u0253\uab40", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\uab61\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\uab36\uab30\u0287\uab32\xfe\ua761\ua7bd\uab40\ua78e\u1d8f\u0287\u1d96\u2c77\uab3c", -2, "gate_violation"),
                ("\u1d88\uab31\u0287\uab48\u1d17\uab38\xfe\u0287\ua7bd\u1d86\u1d92\u1d16\uab4f\u0287", -1, "patrol_timeout"),
                ("\u1d88\uab68\uab40\u1d80\uab61", 0, "receipt:probe"),
                ):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ("\u0287\u0279\u1d99\u0258", "\u028f\u0258\u1d8a", "\u028f\u0258\u1e9d", "\u028f\u0258\uab4d", "\u1eff\u0258\xdf", "\u1efe\u0258\xdf", "\ua761\u0258\xdf", "\u1eff\uab32\uab4d", "\u0287\uab46\u1d99\u1d92"):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        # 双读法展开读法无现行枚举目标, 合成靶锁全读法登记
        for c, tgt in (("\uab48", "r"), ("\uab48", "rr"),
                       ("\ua761", "v"), ("\ua761", "y"), ("\ua761", "vy"),
                       ("\uab40", "o"), ("\uab40", "e"), ("\uab40", "oe"),
                       ("\uab61", "e"), ("\uab61", "i"), ("\uab61", "ie")):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        self.assertEqual(score_ledger._pre_nfkc("\u1e9a\u0140\u013f"), "all")
        self.assertEqual(score_ledger._fold_confusables(
            "\uab32\u1d92\uab61\uab30\uab31\uab64\u1d8f\uab36\u1d83\uab37\uab38\uab39\u1d85\ua78e\uab3c\u1d87\uab46\uab48\uab4c\u1d89\uab68\u1d16\u1d17\uab40\u2c77\uab4f\u1d1d\u1d8c\u1efd\ua761\u1d80\u1d88\u1d86\u1d1f\u1d96\ua7bd\u1d99\u1d8a\u1e9d\uab4d\u1eff"),
            "eeieaaaagglllllnnrrrrrroooeouuvvvybpmmiiusssy")
        for k in ("\u0142\xf3d\u017a", "\u0141\xf3d\u017a", "ma\u0142pa", "\u0111akovo", "stra\xdfe", "caf\xe9", "\xfeing", "\u01c3Kung", "\u0153uvre", "\u017c\xf3\u0142ty", "s\u0142owo", "\u0111i", "paral\xb7lel", "il\xb7lusi\xf3", "l\xb7l", "col\xb7lecci\xf3"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p16_sideways_modifier_double_reading_guard(self):
        # 邮箱意见P16 (P15 刑部残余1): 18 字入表双端同步、
        # ᴯ/ᴻ modifier capital lower 不变形原形入表、大写
        # ꝾꞺꞾ 靠 norm lower、双读法 ꭊ(r/rr) ꭃ/ꭄ(o/e/oe)
        # 入多读法表两读法全关; 改前形近串全 +5 (P16 改前
        # 探针)。同长 gate/patrol 按证据强度选枚举:
        # patrol 形 ẚ/aʾ/ASCII 锚点改前误判 -2 现回 -1,
        # gate 形仍 -2, 歧义平局取重罚; paral·lel/łódź
        # 等真词仍 +5。
        for k, pts, ev in (
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u1d1e\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\u0254\u1d2f\u0258", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u1d3b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u1d4e\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u1d73\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\u0254\u0253\u1d93", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\u1d94\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u1d97\u0253\u0258", 0, "receipt:probe"),
                ("\ua77f\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\ua7bb\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\ua7f7\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\uab43\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\uab44\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\uab4a\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua7fd\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua7ff\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\ua77e\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\ua7ba\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua7be\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\u0254\u0253\uab43", 0, "receipt:probe"),
                ("\xfe\u0279\u0254\u0253\uab44", 0, "receipt:probe"),
                ("\ua77f\ua7bb\u0287\u1d94\xfe\u028b\u1d4e\u1d97\u029f\u0250\u0287\u026a\u0254\u1d3b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u1d73\u1d97\u029f\xfe\u0287\ua7f7\ua7fd\u1d93\u0254\u1d1e\u0287", -1, "patrol_timeout"),
                ("\xfe\uab4a\uab43\u1d2f\u1d93", 0, "receipt:probe"),
                ("\xfe\u1e9a\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfea\u02be\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfea\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250t\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u1e9a\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262a\u02be\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfea\u0287\u0294\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0294a\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0294a\u0294\u0294\u0294\u0294\u0294\u0294\u0294\u0294\u0294\u0294\u0294\u0294", -2, "gate_violation"),
                ):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ("\u028f\u0258\u1e9c", "\u0287\u0279\ua7bf\u0258", "\u0287\u1d73\ua7bf\u1d94", "\u028f\u1d93\u1e9c"):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        # 双读法展开读法无现行枚举目标, 合成靶锁全读法登记
        for c, tgt in (("\uab4a", "r"), ("\uab4a", "rr"), ("\uab43", "o"), ("\uab43", "e"), ("\uab43", "oe"), ("\uab44", "o"), ("\uab44", "e"), ("\uab44", "oe")):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (("\uab4a", "rrr"), ("\uab43", "a"), ("\uab44", "a")):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        self.assertEqual("\u1d2f".lower(), "\u1d2f")  # ᴯ lower 不变形
        self.assertEqual("\u1d3b".lower(), "\u1d3b")  # ᴻ lower 不变形
        self.assertEqual(score_ledger._fold_confusables("\u1d1e\u1d2f\u1d3b\u1d4e\u1d73\u1d93\u1d94\u1d97\u1e9c\ua77f\ua7bb\ua7bf\ua7f7\uab43\uab44\uab4a\ua7fd\ua7ff"),
            "ubnireeosgauioeoerrmm")
        for k in ("\u0142\xf3d\u017a", "\u0141\xf3d\u017a", "ma\u0142pa", "\u0111akovo", "stra\xdfe", "caf\xe9", "\xfeing", "\u01c3Kung", "\u0153uvre", "\u017c\xf3\u0142ty", "s\u0142owo", "\u0111i", "paral\xb7lel", "il\xb7lusi\xf3", "l\xb7l", "col\xb7lecci\xf3", "\uab4a\uab4a\uab4a", "\uab43\uab43\uab43", "\uab44\uab44\uab44"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p17_ligature_double_reading_guard(self):
        # 邮箱意见P17 (P16 刑部残余1): 18 合字入表双端同步、
        # 大写 ꞚꞜꞞꝜꜲꜴꜶꜸꜼ 靠 norm lower (lower 形亲测)、
        # 其余 9 字无大写/lower 不变形原形入表; 合字 16 字
        # 双读法入多读法表全读法关 (ꟓ/ꟕ p/pp、ᵺ t/th),
        # ꝝ/ᴩ 单读法; 改前形近串/第二读法全 +5 (P17 改前
        # 探针)。paral·lel/łódź 等真词仍 +5。
        for k, pts, ev in (
                ("\xfe\u0279\uab41\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\uab42\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\uab50\u0287", -1, "patrol_timeout"),
                ("\u0262\ua79b\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\ua79d\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua79f\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250\u0287\ua75d\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\ua733\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\ua735\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\ua737\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\ua739\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\ua73d\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\ua7d3\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\ua7d5\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u1d7a\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u1d29\u0279\u0254\u0253\u0258", 0, "receipt:probe"),
                ("\u0262\ua79a\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\ua79c\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua79e\u0287", -1, "patrol_timeout"),
                ("\xfe\u0250\u0287\ua75c\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\ua732\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\ua734\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\ua736\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\ua738\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\ua73c\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u0254\u0253\uab41", 0, "receipt:probe"),
                ("\u0262\u0250\u0287\uab42\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\u0250\u0287\u0258\xfe\u028b\uab50\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\uab51\u0271\u0258\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\ua79b\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\xfe\u0279\u0254\u0253\ua79d", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\ua79f\u0254\u0289\u0287", -1, "patrol_timeout"),
                ("\xfe\u0279\ua735\u0253\u0258", 0, "receipt:probe"),
                ("\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua737\u0287", -1, "patrol_timeout"),
                ("\u0262\u0250\u0287\u0258\xfe\ua739\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\u0262\ua733\u1d7a\ua79b\xfe\u028b\uab50\uab41\u029f\ua735\u0287\u026a\u0254\u014b", -2, "gate_violation"),
                ("\ua7d5\ua737\u1d7a\ua75d\uab42\u029f\xfe\u0287\uab51\u0271\u1d6b\ua79d\ua79f\u0287", -1, "patrol_timeout"),
                ("\ua7d3\ua75d\uab41\u0253\ua79b", 0, "receipt:probe"),
                ):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ("\u0287\u0279\uab51\u0258", "\u0287\u0279\u1d6b\u0258", "\u0287\u0279\u0289\u1d6b", "\ua73d\u0258\xdf", "\u0287\ua75d\uab50\u1d6b", "\ua73d\ua79b\xdf"):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        # 展开读法无现行枚举目标, 合成靶锁全读法登记
        for c, tgt in (("\uab41", "o"), ("\uab41", "e"), ("\uab41", "oe"), ("\uab42", "o"), ("\uab42", "e"), ("\uab42", "oe"), ("\uab50", "u"), ("\uab50", "i"), ("\uab50", "ui"), ("\uab51", "u"), ("\uab51", "i"), ("\uab51", "ui"), ("\u1d6b", "u"), ("\u1d6b", "e"), ("\u1d6b", "ue"), ("\ua79b", "a"), ("\ua79b", "e"), ("\ua79b", "ae"), ("\ua79d", "o"), ("\ua79d", "e"), ("\ua79d", "oe"), ("\ua79f", "u"), ("\ua79f", "e"), ("\ua79f", "ue"), ("\ua733", "a"), ("\ua733", "aa"), ("\ua735", "a"), ("\ua735", "o"), ("\ua735", "ao"), ("\ua737", "a"), ("\ua737", "u"), ("\ua737", "au"), ("\ua739", "a"), ("\ua739", "v"), ("\ua739", "av"), ("\ua73d", "a"), ("\ua73d", "y"), ("\ua73d", "ay"), ("\ua7d3", "p"), ("\ua7d3", "pp"), ("\ua7d5", "p"), ("\ua7d5", "pp"), ("\u1d7a", "t"), ("\u1d7a", "th")):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (("\uab41", "a"), ("\uab50", "e"), ("\ua733", "ao"), ("\ua7d5", "b"), ("\u1d7a", "s"), ("\ua73d", "v")):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        self.assertEqual("\ua79a".lower(), "\ua79b")
        self.assertEqual("\ua79c".lower(), "\ua79d")
        self.assertEqual("\ua79e".lower(), "\ua79f")
        self.assertEqual("\ua75c".lower(), "\ua75d")
        self.assertEqual("\ua732".lower(), "\ua733")
        self.assertEqual("\ua734".lower(), "\ua735")
        self.assertEqual("\ua736".lower(), "\ua737")
        self.assertEqual("\ua738".lower(), "\ua739")
        self.assertEqual("\ua73c".lower(), "\ua73d")
        self.assertEqual("\uab41".lower(), "\uab41")  # 无大写/lower 不变形
        self.assertEqual("\uab42".lower(), "\uab42")  # 无大写/lower 不变形
        self.assertEqual("\uab50".lower(), "\uab50")  # 无大写/lower 不变形
        self.assertEqual("\uab51".lower(), "\uab51")  # 无大写/lower 不变形
        self.assertEqual("\u1d6b".lower(), "\u1d6b")  # 无大写/lower 不变形
        self.assertEqual("\ua7d3".lower(), "\ua7d3")  # 无大写/lower 不变形
        self.assertEqual("\ua7d5".lower(), "\ua7d5")  # 无大写/lower 不变形
        self.assertEqual("\u1d7a".lower(), "\u1d7a")  # 无大写/lower 不变形
        self.assertEqual("\u1d29".lower(), "\u1d29")  # 无大写/lower 不变形
        self.assertEqual(score_ledger._fold_confusables("\uab41\uab42\uab50\uab51\u1d6b\ua79b\ua79d\ua79f\ua75d\ua733\ua735\ua737\ua739\ua73d\ua7d3\ua7d5\u1d7a\u1d29"),
            "oeoeuiuiueaeoeueraaaoauavayppppthp")
        for k in ("\u0142\xf3d\u017a", "\u0141\xf3d\u017a", "ma\u0142pa", "\u0111akovo", "stra\xdfe", "caf\xe9", "\xfeing", "\u01c3Kung", "\u0153uvre", "\u017c\xf3\u0142ty", "s\u0142owo", "\u0111i", "paral\xb7lel", "il\xb7lusi\xf3", "l\xb7l", "col\xb7lecci\xf3", "\uab41\uab41\uab41", "\ua733\ua733\ua733", "\ua7d5\ua7d5\ua7d5", "\uab50\uab50\uab50"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p18_abbrev_multi_reading_guard(self):
        # 邮箱意见P18 (P17 刑部残余1 纠正后): 18 字入表双端
        # 同步、大写 ꜺꞋꝮꜨ 靠 norm lower (lower 形亲测)、
        # 其余 14 字无大写/lower 不变形原形入表; 合字/缩写
        # 12 字多读法入多读法表全读法关 (组分+展开 lum/
        # mum/num/rum/tum/um/con/av/us/tz/ts), ꞌᴧᴨᴪᴫꭠ
        # 单读法; ꝰ/ꭩ 经 NFKC 折 ꝯ/ʍ, 靠 ꝯ 合并 u/s/us、
        # ʍ (w,m) 关闭 (亲测 NFKC 形锁下); 改前形近串/组分
        # 读法全 +5 (P18 改前探针)。paral·lel/łódź 真词 +5。
        for k, pts, ev in (
                ('\u0262\ua73b\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0250\u0287\u0279\u0254\u1d27\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u1d28', -2, 'gate_violation'),
                ('\xfe\u0250\u0287\u0279\u0254\u1d2b\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua770\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\ua772\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua773\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\ua774', -2, 'gate_violation'),
                ('\xfe\u0250\u0287\ua775\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\u0262\u0250\ua777\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua778\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0279\ua76f\u0253\u0258', 0, 'receipt:probe'),
                ('\u0262\u0250\ua729\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0279\u0254\u0253\uab60', 0, 'receipt:probe'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\uab67\u026a\u0271\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\uab69\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\u0262\ua73a\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0279\ua76e\u0253\u0258', 0, 'receipt:probe'),
                ('\u0262\u0250\ua728\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\u0262\u0250\u0287\u0258\xfe\ua73b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua772\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua772\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua773\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua774\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua774\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua775\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua775\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua777\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua777\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua778\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\ua76f', -2, 'gate_violation'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua76f\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u028d\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\u0262\ua73b\ua729\uab60\xfe\ua73b\u026a\ua76f\u1d27\ua73b\u0287\u026a\ua76f\u1d28', -2, 'gate_violation'),
                ('\xfe\ua73b\uab67\ua775\ua76f\u1d2b\xfe\ua777\u026a\ua773\uab60\ua76f\ua770\u0287', -1, 'patrol_timeout'),
                ('\xfe\ua775\ua76f\u0253\uab60', 0, 'receipt:probe'),
                ):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ('\ua78c\u0258\xdf', '\u1d2a\u0258\xdf', '\ua78b\u0258\xdf', '\u028f\u0258\ua770', '\u028f\u0258\ua76f', '\u028f\u0258\uab67', '\uab67\ua775\ua770\uab60', '\ua78c\uab60\uab67'):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        # 展开读法无现行枚举目标, 合成靶锁全读法登记
        for c, tgt in (('\ua73b', 'a'), ('\ua73b', 'v'), ('\ua73b', 'av'), ('\ua78c', 'y'), ('\u1d27', 'l'), ('\u1d28', 'n'), ('\u1d2a', 'y'), ('\u1d2b', 'l'), ('\ua770', 'u'), ('\ua770', 's'), ('\ua770', 'us'), ('\ua772', 'l'), ('\ua772', 'u'), ('\ua772', 'm'), ('\ua772', 'lum'), ('\ua773', 'm'), ('\ua773', 'u'), ('\ua773', 'mum'), ('\ua774', 'n'), ('\ua774', 'u'), ('\ua774', 'm'), ('\ua774', 'num'), ('\ua775', 'r'), ('\ua775', 'u'), ('\ua775', 'm'), ('\ua775', 'rum'), ('\ua777', 't'), ('\ua777', 'u'), ('\ua777', 'm'), ('\ua777', 'tum'), ('\ua778', 'u'), ('\ua778', 'm'), ('\ua778', 'um'), ('\ua76f', 'o'), ('\ua76f', 'c'), ('\ua76f', 'n'), ('\ua76f', 'u'), ('\ua76f', 's'), ('\ua76f', 'us'), ('\ua76f', 'con'), ('\ua729', 't'), ('\ua729', 'z'), ('\ua729', 'tz'), ('\uab60', 'e'), ('\uab67', 't'), ('\uab67', 's'), ('\uab67', 'ts'), ('\uab69', 'm'), ('\uab69', 'w'), ('\u028d', 'w'), ('\u028d', 'm')):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('\ua73b', 'o'), ('\ua770', 'o'), ('\ua772', 'a'), ('\ua76f', 'a'), ('\ua729', 's'), ('\uab67', 'z'), ('\uab69', 'a'), ('\uab60', 'a')):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        for up, lo in (("\ua73a", "\ua73b"), ("\ua78b", "\ua78c"),
                       ("\ua76e", "\ua76f"), ("\ua728", "\ua729")):
            self.assertEqual(up.lower(), lo)
        for c in '\u1d27\u1d28\u1d2a\u1d2b\ua770\ua772\ua773\ua774\ua775\ua777\ua778\uab60\uab67\uab69':
            self.assertEqual(c.lower(), c)  # 无大写/lower 不变形
            self.assertEqual(c.upper(), c)
        import unicodedata
        self.assertEqual(unicodedata.normalize("NFKC", "\ua770"), "\ua76f")
        self.assertEqual(unicodedata.normalize("NFKC", "\uab69"), "\u028d")
        self.assertEqual(score_ledger._fold_confusables('\ua73b\ua78c\u1d27\u1d28\u1d2a\u1d2b\ua770\ua772\ua773\ua774\ua775\ua777\ua778\ua76f\ua729\uab60\uab67\uab69'),
            'avylnyluslummumnumrumtumumcontzetsm')
        # 反例: 新字占不形近位不误拦; 真词不误伤
        for k in ('\xfe\u0279\ua73b\u0253\u0258', '\xfe\u0279\u0254\u0253\ua78c', '\u0262\u1d27\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\ua772\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\ua76f\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\xfe\uab60\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287', '\u0262\uab69\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\xfe\u0279\u0254\u0253\ua729', '\u0142\xf3d\u017a', '\u0141\xf3d\u017a', 'ma\u0142pa', '\u0111akovo', 'stra\xdfe', 'caf\xe9', '\xfeing', '\u01c3Kung', '\u0153uvre', '\u017c\xf3\u0142ty', 's\u0142owo', '\u0111i', 'paral\xb7lel', 'il\xb7lusi\xf3', 'l\xb7l', 'col\xb7lecci\xf3', '\ua73b\ua73b\ua73b', '\ua772\ua772\ua772', '\ua770\ua770\ua770', '\uab69\uab69\uab69'):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p19_residual_multi_reading_guard(self):
        # 邮箱意见P19 (P18 残余1): 18 字+Ʝ 入表双端同步、
        # 大写 ꜢꝻỺꝢꜪ 靠 norm lower (lower 形亲测)、Ʝ
        # lower ʝ、其余 13 字 lower 不变形原形入表; 合字/
        # 双义 ꝱꝶꝣꭦꞲʝ 及 ꝼ/ỻ 多读法入多读法表全读法
        # 关 (组分+展开 dum/rum/dz/ll); ᶞ/ᶲ/ᶴ 经 NFKC
        # 折 ð/ɸ/ʃ, 靠 ð/ɸ/ʃ 合并 o/s/t 关闭且原 o/s 位
        # 不回归 (亲测 NFKC 形锁下); 改前形近串/组分读法
        # 全 +5 (P19 改前探针)。paral·lel/łódź 真词 +5。
        for k, pts, ev in (('\u0262\ua723\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0279\u1d9e\u0253\u0258', 0, 'receipt:probe'),
                ('\xfe\u0250\u0287\u0279\u0254\u1efb\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\u0262\u0250\u1db4\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0279\ua78f\u0253\u0258', 0, 'receipt:probe'),
                ('\xfe\u0250\u0287\ua776\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\u1d26\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\ua763\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0279\u0254\u0253\ua72b', 0, 'receipt:probe'),
                ('\xfe\u0279\u1e9f\u0253\u0258', 0, 'receipt:probe'),
                ('\u0262\u1d90\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0279\u0254\u0253\u1d95', 0, 'receipt:probe'),
                ('\u0262\ua722\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0250\u0287\u0279\u0254\u1efa\xfe\u0287\u026a\u0271\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\ua762\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0279\u0254\u0253\ua72a', 0, 'receipt:probe'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua771\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua771\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\u0271\u0258\u0254\ua776\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0250\u0287\u0279\u0254\u029f\xfe\u0287\u026a\ua776\u0258\u0254\u0289\u0287', -1, 'patrol_timeout'),
                ('\xfe\u0279\xf0\u0253\u0258', 0, 'receipt:probe'),
                ('\u0262\u0250\u0283\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\u0279\u1db2\u0253\u0258', 0, 'receipt:probe'),
                ('\u1d26\ua723\u1db4\ua72b\xfe\u028b\u026a\ua78f\u1efb\u1d90\u0287\u026a\u0254\u014b', -2, 'gate_violation'),
                ('\xfe\ua723\u1db4\ua776\ua78f\u1efb\xfe\u0287\u026a\ua771\ua72b\u1e9f\ua771\u1db4', -1, 'patrol_timeout'),
                ('\xfe\ua776\ua78f\u0253\ua72b', 0, 'receipt:probe')):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ('\u028f\u0258\ua77c', '\u028f\u0258\u1db2', '\u028f\u0258\u1d9a', '\u028f\u0258\u1d98', '\ua7b2\u0258\xdf', '\u029d\u0258\xdf', '\u028f\u0258\ua77b', '\u028f\u0258\u0278', '\u028f\u0258\u1db4', '\u1db4\ua776\ua771\ua72b', '\ua7b2\ua72b\ua77c', '\u029d\u1d95\u1d98'):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        # 展开读法无现行枚举目标, 合成靶锁全读法登记
        for c, tgt in (('\ua723', 'a'), ('\u1d9e', 'o'), ('\u1d9e', 'd'), ('\ua77c', 's'), ('\ua77c', 'f'), ('\u1efb', 'l'), ('\u1efb', 'll'), ('\u1db2', 's'), ('\u1db2', 'o'), ('\u1db4', 't'), ('\u1db4', 's'), ('\ua78f', 'o'), ('\ua771', 'd'), ('\ua771', 'u'), ('\ua771', 'm'), ('\ua771', 'dum'), ('\ua776', 'r'), ('\ua776', 'u'), ('\ua776', 'm'), ('\ua776', 'rum'), ('\u1d9a', 's'), ('\u1d26', 'g'), ('\ua763', 'g'), ('\ua763', 'z'), ('\ua72b', 'e'), ('\u1e9f', 'o'), ('\uab66', 'd'), ('\uab66', 'z'), ('\uab66', 'dz'), ('\u1d90', 'a'), ('\u1d95', 'e'), ('\u1d98', 's'), ('\ua7b2', 'j'), ('\ua7b2', 'y'), ('\u029d', 'j'), ('\u029d', 'y'), ('\xf0', 'd'), ('\xf0', 'o'), ('\u0278', 'o'), ('\u0278', 's'), ('\u0283', 's'), ('\u0283', 't')):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('\ua723', 'o'), ('\u1d9e', 'a'), ('\ua77c', 'o'), ('\u1efb', 'a'), ('\ua771', 'a'), ('\ua763', 'a'), ('\uab66', 'a'), ('\ua7b2', 'a'), ('\u029d', 'a'), ('\xf0', 'a'), ('\u0278', 'a'), ('\u0283', 'a'), ('\u1d26', 'a'), ('\ua72b', 'a')):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        for up, lo in (("\ua722", "\ua723"), ("\ua77b", "\ua77c"),
                       ("\u1efa", "\u1efb"), ("\ua762", "\ua763"),
                       ("\ua72a", "\ua72b"), ("\ua7b2", "\u029d")):
            self.assertEqual(up.lower(), lo)
        for c in '\u1d9e\u1db2\u1db4\ua78f\ua771\ua776\u1d9a\u1d26\u1e9f\uab66\u1d90\u1d95\u1d98':
            self.assertEqual(c.lower(), c)  # lower 不变形
        import unicodedata
        self.assertEqual(unicodedata.normalize("NFKC", "\u1d9e"), "\u00f0")
        self.assertEqual(unicodedata.normalize("NFKC", "\u1db2"), "\u0278")
        self.assertEqual(unicodedata.normalize("NFKC", "\u1db4"), "\u0283")
        self.assertEqual(score_ledger._fold_confusables('\ua723\u1d9e\ua77c\u1efb\u1db2\u1db4\ua78f\ua771\ua776\u1d9a\u1d26\ua763\ua72b\u1e9f\uab66\u1d90\u1d95\u1d98\ua7b2\u029d'),
            'aosllstodumrumsggeodzaesjj')
        # 反例: 新字占不形近位不误拦; 真词不误伤
        for k in ('\xfe\u0279\ua723\u0253\u0258', '\u0262\u1d26\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\ua78f\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\ua72b\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\ua771\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\uab66\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\xf0\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0142\xf3d\u017a', '\u0141\xf3d\u017a', 'ma\u0142pa', '\u0111akovo', 'stra\xdfe', 'caf\xe9', '\xfeing', '\u01c3Kung', '\u0153uvre', '\u017c\xf3\u0142ty', 's\u0142owo', '\u0111i', 'paral\xb7lel', 'il\xb7lusi\xf3', 'l\xb7l', 'col\xb7lecci\xf3', 'ma\xf0ur', '\xfea\xf0', '\u0278\u0278\u0278', '\u0283\u0283\u0283', '\ua723\ua723\ua723', '\ua771\ua771\ua771', '\uab66\uab66\uab66', '\ua7b2\ua7b2\ua7b2'):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p20_residual_prenkfc_multi_reading_guard(self):
        # 邮箱意见P20 (P19 残余1): 18 字入表双端同步、大写
        # ꜤꜬꜮꜦꜾꝂꝘꟄꞢꞳꟆ 靠 norm lower (lower 形亲测)、
        # 其余 7 字 lower 不变形原形入表、NFKC 18 字不变
        # (ꭜ 折 ꜧ 覆盖); 双读法 ꜥ=(a,c)/ᶋ=(s,t)/ꜿ=(c,o)
        # 入多读法表全读法关; ŉ 经 NFKC 展开 ʼn 入表为死条,
        # 走 _PRE_NFKC 预映射 ŉ->n + norm 删 ʼ 关拼写形 ʼn
        # (改前形近串/第二读法/ŉ/ʼn 全 +5, P20 改前探针)。
        # paral·lel/łódź/kʼicheʼ 真词 +5。
        for k, pts, ev in (('\u0262\ua725\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\xfe\u0279\u0254\u0253\ua72d', 0, 'receipt:probe'), ('\xfe\u0279\u0254\u0253\ua72f', 0, 'receipt:probe'), ('\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u0149', -2, 'gate_violation'), ('\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u02bcn', -2, 'gate_violation'), ('\u0262\ua724\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\xfe\u0279\u0254\u0253\ua72c', 0, 'receipt:probe'), ('\xfe\u0279\u0254\u0253\ua72e', 0, 'receipt:probe'), ('\u0262\u0250\u1d8b\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\xfe\u0279\ua73f\u0253\u0258', 0, 'receipt:probe'), ('\u0262\ua725\u0287\ua72d\xfe\u028b\u026a\ua73f\u029f\ua725\u0287\u026a\u0254\u0149', -2, 'gate_violation'), ('\xfe\ua725\u0287\u0279\ua73f\u029f\xfe\u0287\u026a\u0271\ua72f\u0254\u0289\u0287', -1, 'patrol_timeout'), ('\xfe\u0279\ua73f\u0253\ua72d', 0, 'receipt:probe')):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ('\u028f\u0258\u1d8b', '\u028f\ua72d\u1d8b', '\u0287\u0279\u0289\ua72f'):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        # 无枚举位主/第二读法合成靶锁全读法登记; ŉ 预映射锁
        for c, tgt in (('\ua725', 'a'), ('\ua725', 'c'), ('\ua72d', 'e'), ('\ua72f', 'e'), ('\u1d8b', 's'), ('\u1d8b', 't'), ('\ua727', 'h'), ('\ua73f', 'c'), ('\ua73f', 'o'), ('\ua743', 'k'), ('\ua759', 'q'), ('\ua794', 'c'), ('\ua795', 'h'), ('\ua7a3', 'k'), ('\uab53', 'x'), ('\uab35', 'f'), ('\u1d81', 'd'), ('\u1d82', 'f'), ('\u1d84', 'k'), ('\u1d8d', 'x'), ('\u1d8e', 'z')):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('\ua725', 'o'), ('\ua72d', 'a'), ('\ua72f', 'a'), ('\u1d8b', 'a'), ('\ua727', 'a'), ('\ua73f', 'a'), ('\ua743', 'a'), ('\ua759', 'a'), ('\ua794', 'a'), ('\ua795', 'a'), ('\ua7a3', 'a'), ('\uab53', 'a'), ('\uab35', 'a'), ('\u1d81', 'a'), ('\u1d82', 'a'), ('\u1d84', 'a'), ('\u1d8d', 'a'), ('\u1d8e', 'a')):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        self.assertEqual(score_ledger._pre_nfkc('\u0149'), "n")
        self.assertNotIn(0x0149, score_ledger._CONFUSABLES)
        for up, lo in (('\ua724', '\ua725'), ('\ua72c', '\ua72d'), ('\ua72e', '\ua72f'), ('\ua726', '\ua727'), ('\ua73e', '\ua73f'), ('\ua742', '\ua743'), ('\ua758', '\ua759'), ('\ua7c4', '\ua794'), ('\ua7a2', '\ua7a3'), ('\ua7b3', '\uab53'), ('\ua7c6', '\u1d8e')):
            self.assertEqual(up.lower(), lo)
        for c in '\u1d8b\ua795\uab35\u1d81\u1d82\u1d84\u1d8d\u0149':
            self.assertEqual(c.lower(), c)  # lower 不变形
        import unicodedata
        self.assertEqual(unicodedata.normalize("NFKC", '\u0149'), '\u02bcn')
        self.assertEqual(unicodedata.normalize("NFKC", '\uab5c'), '\ua727')
        for c in '\ua725\ua72d\ua72f\u1d8b\ua727\ua73f\ua743\ua759\ua794\ua795\ua7a3\uab53\uab35\u1d81\u1d82\u1d84\u1d8d\u1d8e':
            self.assertEqual(unicodedata.normalize("NFKC", c), c)
        self.assertEqual(score_ledger._fold_confusables('\ua725\ua72d\ua72f\u1d8b\ua727\ua73f\ua743\ua759\ua794\ua795\ua7a3\uab53\uab35\u1d81\u1d82\u1d84\u1d8d\u1d8e'),
            'aeeshckqchkxfdfkxz')
        # 反例: 新字占不形近位不误拦; 真词不误伤
        for k in ('\xfe\u0279\ua725\u0253\u0258', '\u0262\ua72d\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\ua73f\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\u0149\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\ua727\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0142\xf3d\u017a', '\u0141\xf3d\u017a', 'ma\u0142pa', '\u0111akovo', 'stra\xdfe', 'caf\xe9', '\xfeing', '\u01c3Kung', '\u0153uvre', '\u017c\xf3\u0142ty', 's\u0142owo', '\u0111i', 'paral\xb7lel', 'il\xb7lusi\xf3', 'l\xb7l', 'col\xb7lecci\xf3', 'ma\xf0ur', '\xfea\xf0', '\u0149', '\u0149\u0149\u0149', 'k\u02bciche\u02bc', 'p\u02bcyat', '\ua725\ua725\ua725', '\u1d8b\u1d8b\u1d8b', '\ua73f\ua73f\ua73f', '\ua759\ua759\ua759', '\u1d8e\u1d8e\u1d8e'):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p21_residual_second_reading_table_guard(self):
        # 邮箱意见P21 (P20 残余1/2): 第二读法 ꜧ=(h,n)/
        # ꝙ=(q,g)/ꬵ=(f,t) 入多读法表 exact0 关闭; 表外
        # 41 字中字形明确 23 字入表双端同步 (ƛ/ǣ/ǽ/ꭥ
        # 双读法), 大写 ƼǢǮǼⱩⱫⱵ 靠 norm lower, 23 字
        # lower 不变形/NFKC 不变 (亲测); 无基字母符号集
        # ƾǂɂʔʕʖʡʢʭ/prime 半环/ᴥ/ꞈ 不入表明标 exact0
        # 仍开 (反例锁 +5), ʼ 已 norm 删符不入死条。
        # 改前形近串/第二读法全 +5 (P21 改前探针 164 例)。
        for k, pts, ev in (('\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\ua727', -2, 'gate_violation'), ('\ua759\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\u0262\u0250\uab35\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\u018d\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\u0262\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u019b\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\u0262\u01e3\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\xfe\u0279\u0254\u0253\u01e3', 0, 'receipt:probe'), ('\u0262\u01fd\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\xfe\u0279\u0254\u0253\u01fd', 0, 'receipt:probe'), ('\u03c1\u03b3\uab65\u03b2\u03b5', 0, 'receipt:probe'), ('\u0262\u01e2\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', -2, 'gate_violation'), ('\xfe\u0279\u0254\u0253\u01fc', 0, 'receipt:probe'), ('\u018d\u01e3\uab35\u0258\xfe\u028b\u026a\u0254\u019b\u0250\u0287\u026a\u0254\ua727', -2, 'gate_violation'), ('\xfe\u01fd\u0287\u0279\u0254\u019b\xfe\u0287\u026a\u0271\u0258\u0254\u0289\uab35', -1, 'patrol_timeout'), ('\xfe\u0279\u0254\u0253\u01e3', 0, 'receipt:probe')):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ('\u019b\u0258\xdf', '\u028f\u0258\u01bb', '\u028f\u0258\u01bd', '\u028f\u0258\u1d24', '\u028f\u0258\u01bc', '\u019b\u0258\u01bd', '\u0287\u0279\u0289\u01fd'):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        # 无枚举位主/第二读法合成靶锁全读法登记
        for c, tgt in (('\u018d', 'g'), ('\u019b', 'l'), ('\u019b', 'y'), ('\u01bb', 's'), ('\u01bd', 's'), ('\u01e3', 'a'), ('\u01e3', 'e'), ('\u01ef', 'z'), ('\u01fd', 'a'), ('\u01fd', 'e'), ('\u1d24', 's'), ('\u02ac', 'w'), ('\u1d6d', 'd'), ('\u1d6e', 'f'), ('\u1d76', 'z'), ('\ua7fb', 'f'), ('\uab54', 'x'), ('\uab55', 'x'), ('\uab56', 'x'), ('\uab57', 'x'), ('\uab58', 'x'), ('\uab59', 'x'), ('\uab65', 'o'), ('\uab65', 'w'), ('\u2c6a', 'k'), ('\u2c6c', 'z'), ('\u2c76', 'h'), ('\ua727', 'h'), ('\ua727', 'n'), ('\ua759', 'q'), ('\ua759', 'g'), ('\uab35', 'f'), ('\uab35', 't')):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('\u018d', 'a'), ('\u019b', 'a'), ('\u01bb', 'a'), ('\u01bd', 'a'), ('\u01ef', 'a'), ('\u1d24', 'a'), ('\u02ac', 'a'), ('\u1d6d', 'a'), ('\u1d6e', 'a'), ('\u1d76', 'a'), ('\ua7fb', 'a'), ('\uab54', 'a'), ('\uab55', 'a'), ('\uab56', 'a'), ('\uab57', 'a'), ('\uab58', 'a'), ('\uab59', 'a'), ('\uab65', 'a'), ('\u2c6a', 'a'), ('\u2c6c', 'a'), ('\u2c76', 'a'), ('\u01e3', 'o'), ('\u01fd', 'o'), ('\ua727', 'a'), ('\ua759', 'a'), ('\uab35', 'a')):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c in '\u01be\u01c2\u0242\u0294\u0295\u0296\u02a1\u02a2\u02ad\u02b9\u02ba\u02bb\u02bd\u02be\u02bf\u1d25\ua788':
            self.assertNotIn(ord(c), score_ledger._CONFUSABLES)
            self.assertNotIn(c, score_ledger._CONFUSABLE_MULTI)
        self.assertNotIn(0x02bc, score_ledger._CONFUSABLES)
        for up, lo in (('\u01bc', '\u01bd'), ('\u01e2', '\u01e3'), ('\u01ee', '\u01ef'), ('\u01fc', '\u01fd'), ('\u2c69', '\u2c6a'), ('\u2c6b', '\u2c6c'), ('\u2c75', '\u2c76')):
            self.assertEqual(up.lower(), lo)
        for c in '\u018d\u019b\u01bb\u01bd\u01e3\u01ef\u01fd\u1d24\u02ac\u1d6d\u1d6e\u1d76\ua7fb\uab54\uab55\uab56\uab57\uab58\uab59\uab65\u2c6a\u2c6c\u2c76':
            self.assertEqual(c.lower(), c)  # lower 不变形
        import unicodedata
        for c in '\u018d\u019b\u01bb\u01bd\u01e3\u01ef\u01fd\u1d24\u02ac\u1d6d\u1d6e\u1d76\ua7fb\uab54\uab55\uab56\uab57\uab58\uab59\uab65\u2c6a\u2c6c\u2c76':
            self.assertEqual(unicodedata.normalize("NFKC", c), c)
        self.assertEqual(score_ledger._fold_confusables('\u018d\u019b\u01bb\u01bd\u01e3\u01ef\u01fd\u1d24\u02ac\u1d6d\u1d6e\u1d76\ua7fb\uab54\uab55\uab56\uab57\uab58\uab59\uab65\u2c6a\u2c6c\u2c76'),
            'glssezeswdfzfxxxxxxokzh')
        # 反例/明标残余不误拦; 真词不误伤
        for k in ('\u0262\u018d\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\xfe\u0279\u01e3\u0253\u0258', '\u0262\ua727\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\ua759\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\uab35\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\u019b\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u03c1\u03b3\u03bf\u03b2\uab65', '\u0294\u0250\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\u0250\u01c2\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\xfe\u0279\u0295\u0253\u0258', '\u0262\u0250\u0287\u0258\xfe\u028b\u02b9\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\u0250\u0287\u0258\xfe\ua788\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0262\u1d25\u0287\u0258\xfe\u028b\u026a\u0254\u029f\u0250\u0287\u026a\u0254\u014b', '\u0142\xf3d\u017a', '\u0141\xf3d\u017a', 'ma\u0142pa', '\u0111akovo', 'stra\xdfe', 'caf\xe9', '\xfeing', '\u01c3Kung', '\u0153uvre', '\u017c\xf3\u0142ty', 's\u0142owo', '\u0111i', 'paral\xb7lel', 'il\xb7lusi\xf3', 'l\xb7l', 'col\xb7lecci\xf3', 'ma\xf0ur', '\xfea\xf0', '\u0149', 'k\u02bciche\u02bc', 'p\u02bcyat', '\u018d\u018d\u018d', '\u019b\u019b\u019b', '\u01e3\u01e3\u01e3', '\u01fd\u01fd\u01fd', '\uab54\uab54\uab54', '\u2c6a\u2c6a\u2c6a', '\u2c76\u2c76\u2c76', '\ua7fb\ua7fb\ua7fb', '\u02ac\u02ac\u02ac', '\uab65\uab65\uab65', '\u0294a\u0294a', '\u01c2\u01c2\u01c2'):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_p22_expansion_table_guard(self):
        # 邮箱意见P22 (P21 刑部扩围 49 字): spacing
        # modifier 16 字 (任务书称 15, 逐字清单实 16,
        # 16+1+1+31=49) 与 𝼎 倒喉塞无基字母
        # 同口径明标不入 exact0 仍开 (反例锁 +5); 入表
        # 32 字 (ⅎ/𐞀/Extended-G 除
        # 𝼎 外 30 字) 双端同步, 双读法/合字
        # 10 字入多读法表全读法登记; 49 字 lower 不变形
        # /NFKC 不变 (亲测)。扫描口径: 只处置扩围清单
        # 49 字, latinlike 表外审计仍非穷尽。改前
        # exact0/合成靶全 +5/False (P22 改前探针)。
        for k, pts, ev in (('ɢ𐞀ʇɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔʟɐʇɪɔ𝼀', -2, 'gate_violation'), ('𝼁ɐʇɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('𝼂ɐʇɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔ𝼄ɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔ𝼅ɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔ𝼆ɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔʟɐʇɪɔ𝼇', -2, 'gate_violation'), ('þ𝼈ɔɓɘ', 0, 'receipt:probe'), ('ɢɐ𝼉ɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋ𝼊ɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐ𝼋ɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐ𝼌ɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐ𝼍ɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔ𝼑ɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔ𝼓ɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔʟɐʇɪɔ𝼔', -2, 'gate_violation'), ('þ𝼕ɔɓɘ', 0, 'receipt:probe'), ('þ𝼖ɔɓɘ', 0, 'receipt:probe'), ('ɢɐ𝼗ɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋ𝼚ɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('þɹ𝼛ɓɘ', 0, 'receipt:probe'), ('ɢɐ𝼜ɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('𝼁𐞀𝼋ǣþʋ𝼊ɔ𝼆ɐʇɪɔ𝼀', -2, 'gate_violation'), ('þɐ𝼗𝼈ɔ𝼄þʇ𝼚ɱɘɔʉ𝼍', -1, 'patrol_timeout'), ('þ𝼕𝼛ɓɘ', 0, 'receipt:probe')):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ('𝼆ɘß', 'ʏɘ𝼋', 'ʏɘ𝼌', 'ʏɘ𝼗', 'ʏɘ𝼜', 'ʏɘ𝼞', '𝼆ɘ𝼞', '𝼗𝼖ʉɘ'):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        # 无枚举位主/第二/组分读法合成靶锁全读法登记
        for c, tgt in (('ⅎ', 'f'), ('ⅎ', 'j'), ('𐞀', 'a'), ('𐞀', 'aa'), ('𝼀', 'f'), ('𝼀', 'n'), ('𝼀', 'fn'), ('𝼁', 'g'), ('𝼂', 'g'), ('𝼃', 'k'), ('𝼄', 'l'), ('𝼅', 'l'), ('𝼆', 'y'), ('𝼆', 'l'), ('𝼇', 'n'), ('𝼈', 'r'), ('𝼉', 't'), ('𝼊', 'i'), ('𝼋', 's'), ('𝼋', 't'), ('𝼌', 's'), ('𝼌', 't'), ('𝼍', 't'), ('𝼏', 'c'), ('𝼐', 'k'), ('𝼑', 'l'), ('𝼒', 'd'), ('𝼒', 'z'), ('𝼒', 'dz'), ('𝼓', 'l'), ('𝼔', 'n'), ('𝼕', 'r'), ('𝼖', 'r'), ('𝼗', 't'), ('𝼗', 's'), ('𝼗', 'ts'), ('𝼘', 'z'), ('𝼙', 'd'), ('𝼙', 'z'), ('𝼙', 'dz'), ('𝼚', 'i'), ('𝼛', 'o'), ('𝼜', 't'), ('𝼜', 's'), ('𝼜', 'ts'), ('𝼝', 'c'), ('𝼞', 's')):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c, tgt in (('ⅎ', 'a'), ('𐞀', 'o'), ('𝼀', 'a'), ('𝼁', 'a'), ('𝼂', 'a'), ('𝼃', 'a'), ('𝼄', 'a'), ('𝼅', 'a'), ('𝼆', 'a'), ('𝼇', 'a'), ('𝼈', 'a'), ('𝼉', 'a'), ('𝼊', 'a'), ('𝼋', 'a'), ('𝼌', 'a'), ('𝼍', 'a'), ('𝼏', 'a'), ('𝼐', 'a'), ('𝼑', 'a'), ('𝼒', 'a'), ('𝼓', 'a'), ('𝼔', 'a'), ('𝼕', 'a'), ('𝼖', 'a'), ('𝼗', 'a'), ('𝼘', 'a'), ('𝼙', 'a'), ('𝼚', 'a'), ('𝼛', 'a'), ('𝼜', 'a'), ('𝼝', 'a'), ('𝼞', 'a')):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c in 'ˀˁˆˇˈˉˊˋˌˍˎˏːˑˬˮ𝼎':
            self.assertNotIn(ord(c), score_ledger._CONFUSABLES)
            self.assertNotIn(c, score_ledger._CONFUSABLE_MULTI)
        import unicodedata
        for c in 'ˀˁˆˇˈˉˊˋˌˍˎˏːˑˬˮⅎ𐞀𝼀𝼁𝼂𝼃𝼄𝼅𝼆𝼇𝼈𝼉𝼊𝼋𝼌𝼍𝼎𝼏𝼐𝼑𝼒𝼓𝼔𝼕𝼖𝼗𝼘𝼙𝼚𝼛𝼜𝼝𝼞':
            self.assertEqual(c.lower(), c)  # lower 不变形
            self.assertEqual(unicodedata.normalize("NFKC", c), c)
        self.assertEqual(score_ledger._fold_confusables('ⅎ𐞀𝼀𝼁𝼂𝼃𝼄𝼅𝼆𝼇𝼈𝼉𝼊𝼋𝼌𝼍𝼏𝼐𝼑𝼒𝼓𝼔𝼕𝼖𝼗𝼘𝼙𝼚𝼛𝼜𝼝𝼞'),
            'faafnggkllynrtisstckldzlnrrtszdziotscs')
        # 反例/明标残余不误拦; 真词不误伤
        for k in ('þɹɔɓⅎ', 'þɹ𐞀ɓɘ', 'ɢ𝼀ʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼁ʇɘþʋɪɔʟɐʇɪɔŋ', '𝼃ɐʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼆ʇɘþʋɪɔʟɐʇɪɔŋ', '𝼏ɐʇɘþʋɪɔʟɐʇɪɔŋ', '𝼐ɐʇɘþʋɪɔʟɐʇɪɔŋ', '𝼒ɐʇɘþʋɪɔʟɐʇɪɔŋ', '𝼙ɐʇɘþʋɪɔʟɐʇɪɔŋ', '𝼝ɐʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢɐ𝼞ɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼋ʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼗ʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˀʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˁʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˆʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˇʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˈʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˉʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˊʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˋʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˌʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˍʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˎʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˏʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢːʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˑʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˬʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢˮʇɘþʋɪɔʟɐʇɪɔŋ', 'ˀɐʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢɐʇɘþˇɪɔʟɐʇɪɔŋ', 'ɢɐʇɘþʋˈɔʟɐʇɪɔŋ', 'ɢɐʇɘþʋːɔʟɐʇɪɔŋ', '𝼎ɐʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼎ʇɘþʋɪɔʟɐʇɪɔŋ', 'þɹ𝼎ɓɘ', 'łódź', 'Łódź', 'małpa', 'đakovo', 'straße', 'café', 'þing', 'ǃKung', 'œuvre', 'żółty', 'słowo', 'đi', 'paral·lel', 'il·lusió', 'l·l', 'col·lecció', 'maður', 'það', 'ŉ', 'kʼicheʼ', 'pʼyat', 'ˈhəˈləʊ', 'ˌɪntəˈnæʃnəl', 'ʔaʔa', 'ǂǂǂ', '回执', 'բարև', 'пробе', 'ⅎⅎⅎ', '𐞀𐞀𐞀', '𝼀𝼀𝼀', '𝼁𝼁𝼁', '𝼂𝼂𝼂', '𝼃𝼃𝼃', '𝼄𝼄𝼄', '𝼅𝼅𝼅', '𝼆𝼆𝼆', '𝼇𝼇𝼇', '𝼈𝼈𝼈', '𝼉𝼉𝼉', '𝼊𝼊𝼊', '𝼋𝼋𝼋', '𝼌𝼌𝼌', '𝼍𝼍𝼍', '𝼏𝼏𝼏', '𝼐𝼐𝼐', '𝼑𝼑𝼑', '𝼒𝼒𝼒', '𝼓𝼓𝼓', '𝼔𝼔𝼔', '𝼕𝼕𝼕', '𝼖𝼖𝼖', '𝼗𝼗𝼗', '𝼘𝼘𝼘', '𝼙𝼙𝼙', '𝼚𝼚𝼚', '𝼛𝼛𝼛', '𝼜𝼜𝼜', '𝼝𝼝𝼝', '𝼞𝼞𝼞', 'ˀˀˀ', 'ˁˁˁ', 'ˆˆˆ', 'ˇˇˇ', 'ˈˈˈ', 'ˉˉˉ', 'ˊˊˊ', 'ˋˋˋ', 'ˌˌˌ', 'ˍˍˍ', 'ˎˎˎ', 'ˏˏˏ', 'ːːː', 'ˑˑˑ', 'ˬˬˬ', 'ˮˮˮ', '𝼎𝼎𝼎'):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))
        for pv in ('ʏɘ𝼘',):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(pv))

    def test_p23_expansion_table_guard(self):
        # 邮箱意见P23 (P22 刑部扩围 16 字): 基字母形
        # 7 字 ↄ/𝼥-𝼪 入表双端同步 (主读法
        # c/d/l/n/r/s/t; ↄ 形近 ɔ 双读法 (c,o)
        # 同 ꜿ 先例入 MULTI 104, 余 6 hook 字
        # 单读法维持明标; Ↄ 大写形经 lower 命中
        # ↄ 的 c/o 双读法);
        # tone modifier 9 字 U+A717-A71F 无基字母
        # 与 spacing 同口径明标不入 exact0 仍开
        # (反例锁 +5); 16 字 lower 不变形/NFKC 不变
        # (亲测)。扫描口径扩至 1DF2A/A717-A71F/
        # 2184, latinlike 表外审计仍非穷尽。改前
        # exact0/合成靶全 +5/False (P23 改前探针)。
        for k, pts, ev in (('ɢɐʇɘþʋɪɔ𝼦ɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔʟɐʇɪɔ𝼧', -2, 'gate_violation'), ('þ𝼨ɔɓɘ', 0, 'receipt:probe'), ('ɢɐ𝼪ɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐ𝼪ɘþʋɪɔ𝼦ɐʇɪɔ𝼧', -2, 'gate_violation'), ('þɐ𝼪𝼨ɔ𝼦þʇɪɱɘɔʉʇ', -1, 'patrol_timeout'), ('þ𝼨ɔɓɘ', 0, 'receipt:probe'), ('ꝓɿↄƃꬳ', 0, 'receipt:probe'), ('ꝓꬱʈɿↄꬷꝩʈıꬺꬳꬾʊʈ', -1, 'patrol_timeout'), ('ꞡꬱʈꬳꝩꝩıↄꬷꬱʈıꬾꞑ', -2, 'gate_violation')):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ('ʏɘ𝼩', 'ʏɘ𝼩', '𝼪𝼨ʉɘ'):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        for c, tgt in (('ↄ', 'c'), ('ↄ', 'o'), ('𝼥', 'd'), ('𝼦', 'l'), ('𝼧', 'n'), ('𝼨', 'r'), ('𝼩', 's'), ('𝼪', 't')):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        self.assertTrue(score_ledger._fold_matches("\u2183".lower(), "c"))
        self.assertTrue(score_ledger._fold_matches("\u2183".lower(), "o"))
        self.assertEqual(len(score_ledger._CONFUSABLES), 692)
        self.assertEqual(len(score_ledger._CONFUSABLE_MULTI), 119)
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['ↄ'], ('c', 'o'))
        for c in '𝼥𝼦𝼧𝼨𝼩𝼪':
            self.assertNotIn(c, score_ledger._CONFUSABLE_MULTI)
        for c, tgt in (('ↄ', 'a'), ('𝼥', 'a'), ('𝼦', 'a'), ('𝼧', 'a'), ('𝼨', 'a'), ('𝼩', 'a'), ('𝼪', 'a')):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        for c in 'ꜗꜘꜙꜚꜛꜜꜝꜞꜟ':
            self.assertNotIn(ord(c), score_ledger._CONFUSABLES)
            self.assertNotIn(c, score_ledger._CONFUSABLE_MULTI)
        import unicodedata
        for c in 'ↄ𝼥𝼦𝼧𝼨𝼩𝼪ꜗꜘꜙꜚꜛꜜꜝꜞꜟ':
            self.assertEqual(c.lower(), c)
            self.assertEqual(unicodedata.normalize("NFKC", c), c)
        self.assertEqual(score_ledger._fold_confusables('ↄ𝼥𝼦𝼧𝼨𝼩𝼪'), 'cdlnrst')
        for k in ('ↄɐʇɘþʋɪɔʟɐʇɪɔŋ', '𝼥ɐʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢↄʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼥ʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼦ʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼧ʇɘþʋɪɔʟɐʇɪɔŋ', 'þɹ𝼨ɓɘ', 'ɢɐ𝼩ɘþʋɪɔʟɐʇɪɔŋ', 'ɢ𝼪ʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜗʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜘʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜙʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜚʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜛʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜜʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜝʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜞʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜟʇɘþʋɪɔʟɐʇɪɔŋ', 'ꜗɐʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢɐʇɘþꜛɪɔʟɐʇɪɔŋ', 'ɢɐʇɘþʋꜝɔʟɐʇɪɔŋ', 'þɹꜟɓɘ', 'łódź', 'Łódź', 'małpa', 'đakovo', 'straße', 'café', 'þing', 'ǃKung', 'œuvre', 'żółty', 'słowo', 'đi', 'paral·lel', 'il·lusió', 'l·l', 'col·lecció', 'maður', 'það', 'ŉ', 'kʼicheʼ', 'pʼyat', 'ˈhəˈləʊ', 'ˌɪntəˈnæʃnəl', 'ʔaʔa', 'ǂǂǂ', '回执', 'բարև', 'пробе', 'ↄↄↄ', '𝼥𝼥𝼥', '𝼦𝼦𝼦', '𝼧𝼧𝼧', '𝼨𝼨𝼨', '𝼩𝼩𝼩', '𝼪𝼪𝼪', 'ꜗꜗꜗ', 'ꜘꜘꜘ', 'ꜙꜙꜙ', 'ꜚꜚꜚ', 'ꜛꜛꜛ', 'ꜜꜜꜜ', 'ꜝꜝꜝ', 'ꜞꜞꜞ', 'ꜟꜟꜟ'):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))
        for pv in ('ʏꜚß',):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(pv))

    def test_p24_latinlike_outside_audit_guard(self):
        # 邮箱意见P24 (latinlike 表外逐字审计扩围
        # 一档): 全域亲算口径外未登记恰 40 字
        # (modifier small 33+连字 7, 全 lower 不变/
        # NFKC 变化) 逐字入表双端同步 CONF 623
        # MULTI 105; 33 字读法继承 NFKC 目标
        # (ᶨ 继承 ʝ 双读法 (j,y)), ᶿ 目标 θ=o
        # 单读法同入合并, 连字只入展开读法
        # ff/fi/fl/ffi/ffl/st/st 单字母分量不入;
        # score 占位改前已由 NFKC/跨脚本关,
        # direct fold 改前全 False 改后全 True
        # (P24 改前/改后探针); 口径内 44 字无基
        # 字母集不变 exact0 仍开锁残余; 扫描口径
        # 扩至 +1D80-1DBF+FB00-FB06, 他脚本/
        # 非 L 类/未来 Unicode 仍非穷尽明标。
        for k, pts, ev in (('ɢᶛʇɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇᶟþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ᶢɐʇɘþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋᶤɔʟɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔᶩɐʇɪɔŋ', -2, 'gate_violation'), ('ɢɐʇɘþʋɪɔʟɐʇɪɔᶮ', -2, 'gate_violation'), ('þɹᶱɓɘ', 0, 'receipt:probe'), ('þɹᶿɓɘ', 0, 'receipt:probe'), ('þɹθɓɘ', 0, 'receipt:probe'), ('ᶢᶛᶵᶟþʋɪɔʟɐʇɪɔŋ', -2, 'gate_violation')):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ('ʏɘᶳ', 'ᶨɘß'):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        for c, tgt in (('ᶛ', 'a'), ('ᶝ', 'c'), ('ᶟ', 'e'), ('ᶠ', 'f'), ('ᶡ', 'j'), ('ᶢ', 'g'), ('ᶣ', 'h'), ('ᶤ', 'i'), ('ᶥ', 'i'), ('ᶦ', 'i'), ('ᶧ', 'i'), ('ᶨ', 'j'), ('ᶨ', 'y'), ('ᶩ', 'l'), ('ᶪ', 'l'), ('ᶫ', 'l'), ('ᶬ', 'm'), ('ᶭ', 'm'), ('ᶮ', 'n'), ('ᶯ', 'n'), ('ᶰ', 'n'), ('ᶱ', 'o'), ('ᶳ', 's'), ('ᶵ', 't'), ('ᶶ', 'u'), ('ᶷ', 'u'), ('ᶸ', 'u'), ('ᶹ', 'v'), ('ᶺ', 'v'), ('ᶻ', 'z'), ('ᶼ', 'z'), ('ᶽ', 'z'), ('ᶾ', 'z'), ('ᶿ', 'o'), ('θ', 'o'), ('ﬀ', 'ff'), ('ﬁ', 'fi'), ('ﬂ', 'fl'), ('ﬃ', 'ffi'), ('ﬄ', 'ffl'), ('ﬅ', 'st'), ('ﬆ', 'st')):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        self.assertEqual(len(score_ledger._CONFUSABLES), 692)
        self.assertEqual(len(score_ledger._CONFUSABLE_MULTI), 119)
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['ᶨ'], ('j', 'y'))
        for c, tgt in (('ᶛ', 'o'), ('ᶿ', 'a'), ('θ', 'e'), ('ﬁ', 'f'), ('ﬁ', 'i'), ('ﬆ', 's'), ('ﬆ', 't')):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        import unicodedata
        for c in 'ᶛᶝᶟᶠᶡᶢᶣᶤᶥᶦᶧᶨᶩᶪᶫᶬᶭᶮᶯᶰᶱᶳᶵᶶᶷᶸᶹᶺᶻᶼᶽᶾᶿﬀﬁﬂﬃﬄﬅﬆ':
            self.assertEqual(c.lower(), c)
            self.assertNotEqual(unicodedata.normalize("NFKC", c), c)
        for k in ('ᶠɐʇɘþʋɪɔʟɐʇɪɔŋ', 'ᶻɐʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢꜗʇɘþʋɪɔʟɐʇɪɔŋ', 'ɢʔʇɘþʋɪɔʟɐʇɪɔŋ', 'łódź', 'straße', 'café', 'paral·lel', 'œuvre', '回执', 'բարև', 'пробе', 'θεωρία', 'αθήνα', 'eﬀect', 'ﬁle', 'ﬂag', 'ﬆop', 'aᶿa', 'ﬀﬀﬀ', 'θθθ', 'ᶛᶛᶛ', 'ᶿᶿᶿ', 'ﬆﬆﬆ'):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))
        points, *_ = score_ledger.score_one(
            {"kind": "receipt", "probe": 'ʏɘﬆ',
             "result": "done", "review": "pass",
             "evidence": ["README.md"]}, ROOT)
        self.assertEqual(points, 5)

    def test_p25_greek_basic_audit_guard(self):
        # 邮箱意见P25 (希腊基本区 0370-03FF
        # 逐字审计扩围一档, 承 P24 残余2):
        # 全区 L 类 129 已登记 32 未登记 97,
        # 字形证据者 57 字入表双端同步, 返工
        # 大写 12 字 (ΓΔΘΛΞΠΣΦΨΩΏϴ) 入表
        # CONF 692 MULTI 119 (tonos 变体
        # 随基字母、NFKC 符号变体继承目标、
        # λl/φo/ψy/ζz/ςc、古体同形 ϜFϝf
        # ͿJϳjϘQϙqϷPϸpϺMϻm 等; 双读法
        # λ/φ/ψ/ϕ/ϖ/ͻͼͽϽϾϿ/Λ/Φ/Ψ 入
        # MULTI); 字形≠小写读法大写 (ΣΞΔΩΏ
        # ΜΝΗΉΥΎΫϒϓϔϹ) 走 _PRE_NFKC
        # 预映射防 lower/NFKC 丢形 (刑部封驳
        # 返工, 原大写 10 字误称 9 订正);
        # 不入 28 字明标 (heta/sampi/koppa
        # 形、无基标记、δ/ξ、COPTIC 14 字
        # 不动); 改前 έ/ό/ϕ/ψ/λ 与大写占位
        # exact0 全希腊串 +5、direct fold
        # 全 False, 改后全关; 44 字无基集
        # 不变; 扫描
        # 口径扩至 0370-03FF, 1F00-1FFF/
        # 他脚本/非 L 类仍非穷尽明标。
        for k, pts, ev in (('ργοβέ', 0, 'receipt:probe'), ('ργόβε', 0, 'receipt:probe'), ('ργϕβε', 0, 'receipt:probe'), ('ράτγολδτιϻέουτ', -1, 'patrol_timeout'), ('ɢάτέþʋίɔʟάτίɔή', -2, 'gate_violation'), ('ργοβΣ', 0, 'receipt:probe'), ('ργοβΞ', 0, 'receipt:probe'), ('ργΩβε', 0, 'receipt:probe'), ('ργΏβε', 0, 'receipt:probe'), ('ΡΓΩΒΕ', 0, 'receipt:probe'), ('ρΔτγολϟτιμεουτ', -1, 'patrol_timeout'), ('ράτγολϟτιΜέουτ', -1, 'patrol_timeout')):
            points, _r, _f, event = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual((points, event), (pts, ev), repr(k))
        for pv in ('τγψε', 'ψέφ', 'λέφ', 'τγυΣ', 'τγυΞ', 'Υέφ', 'Ύέφ', 'Ϋέφ', 'ϒέφ', 'ϓέφ', 'ϔέφ'):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": pv,
                 "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 0, repr(pv))
        for c, tgt in (('ά', 'a'), ('έ', 'e'), ('ή', 'n'), ('ί', 'i'), ('ό', 'o'), ('ύ', 'u'), ('ώ', 'w'), ('ΐ', 'i'), ('ΰ', 'u'), ('ϊ', 'i'), ('ϋ', 'u'), ('Ά', 'A'), ('Έ', 'E'), ('Ή', 'H'), ('Ί', 'I'), ('Ό', 'O'), ('Ύ', 'Y'), ('Ϊ', 'I'), ('Ϋ', 'Y'), ('ϐ', 'b'), ('ϑ', 'o'), ('ϕ', 'o'), ('ϕ', 's'), ('ϖ', 'n'), ('ϖ', 'w'), ('ϰ', 'k'), ('ϱ', 'p'), ('ϵ', 'e'), ('ϲ', 'c'), ('Ϲ', 'C'), ('ϒ', 'Y'), ('ϓ', 'Y'), ('ϔ', 'Y'), ('λ', 'l'), ('λ', 'y'), ('φ', 'o'), ('φ', 's'), ('ψ', 'y'), ('ψ', 'u'), ('ζ', 'z'), ('ς', 'c'), ('ͻ', 'c'), ('ͻ', 'o'), ('ͼ', 'c'), ('ͽ', 'o'), ('Ͻ', 'C'), ('Ͼ', 'c'), ('Ͽ', 'o'), ('Ϝ', 'F'), ('ϝ', 'f'), ('Ϳ', 'J'), ('ϳ', 'j'), ('Ϙ', 'Q'), ('ϙ', 'q'), ('ϼ', 'p'), ('Ϗ', 'K'), ('ϗ', 'k'), ('Ϛ', 'C'), ('ϛ', 'c'), ('Ϸ', 'P'), ('ϸ', 'p'), ('Ϻ', 'M'), ('ϻ', 'm'), ('Γ', 'R'), ('Δ', 'A'), ('Θ', 'O'), ('Λ', 'L'), ('Λ', 'l'), ('Λ', 'y'), ('Ξ', 'E'), ('Π', 'N'), ('Σ', 'E'), ('Φ', 'O'), ('Φ', 'o'), ('Φ', 's'), ('Ψ', 'Y'), ('Ψ', 'y'), ('Ψ', 'u'), ('Ω', 'O'), ('Ώ', 'O'), ('ϴ', 'O')):
            self.assertTrue(score_ledger._fold_matches(c, tgt), (c, tgt))
        self.assertEqual(len(score_ledger._CONFUSABLES), 692)
        self.assertEqual(len(score_ledger._CONFUSABLE_MULTI), 119)
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['λ'], ('l', 'y'))
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['φ'], ('o', 's'))
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['ψ'], ('y', 'u'))
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['ϖ'], ('n', 'w'))
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['Λ'], ('l', 'y'))
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['Φ'], ('o', 's'))
        self.assertEqual(score_ledger._CONFUSABLE_MULTI['Ψ'], ('y', 'u'))
        self.assertEqual(score_ledger._pre_nfkc('ΣΞΔΩΏΜΝΗΉΥΎΫϒϓϔϹ'), 'ΕΕAΟΟϺΠHHΨΨΨΨΨΨϚ')
        for c, tgt in (('λ', 'a'), ('φ', 'e'), ('ψ', 'a'), ('ϖ', 'o'), ('ζ', 's'), ('ς', 's'), ('ϲ', 'o'), ('ϵ', 'c'), ('Σ', 'a'), ('Ξ', 'o'), ('Δ', 'e'), ('Ω', 'e'), ('Γ', 'e'), ('δ', 'd'), ('δ', 'a'), ('ξ', 'x'), ('Ϟ', 'z'), ('ϟ', 'z'), ('Ϡ', 'm'), ('Ͱ', 'h'), ('ͷ', 'n')):
            self.assertFalse(score_ledger._fold_matches(c, tgt), (c, tgt))
        import unicodedata
        greek_l = [chr(o) for o in range(0x370, 0x400)
                   if unicodedata.category(chr(o)).startswith('L')]
        self.assertEqual(len(greek_l), 129)
        self.assertEqual(
            sum(ord(c) in score_ledger._CONFUSABLES for c in greek_l), 101)
        self.assertEqual(len('ͰͱͲͳʹͶͷͺδξϞϟϠϡϢϣϤϥϦϧϨϩϪϫϬϭϮϯ'), 28)
        for c in 'ͰͱͲͳʹͶͷͺδξϞϟϠϡϢϣϤϥϦϧϨϩϪϫϬϭϮϯ':
            self.assertNotIn(ord(c), score_ledger._CONFUSABLES)
            self.assertNotIn(c, score_ledger._CONFUSABLE_MULTI)
        for k in ('θεωρία', 'αθήνα', 'άλφα', 'ψυχή', 'φως', 'ζήτα', 'λήμμα', 'κόσμος', 'πατέρας', 'μητέρα', 'σχολείο', 'βιβλίο', 'αγάπη', 'ειρήνη', 'θάλασσα', 'ουρανός', 'ήλιος', 'φεγγάρι', 'αστέρι', 'νερό', 'ψωμί', 'κρασί', 'λόγος', 'χρόνος', 'ΑΘΗΝΑ', 'ΕΛΛΑΔΑ', 'ΘΕΩΡΙΑ', 'ΨΥΧΗ', 'ΦΩΣ', 'ΛΟΓΟΣ', 'ΜΗΤΕΡΑ', 'ΠΑΤΕΡΑΣ', 'ΣΧΟΛΕΙΟ', 'ΩΜΕΓΑ', 'ΔΕΛΤΑ', 'ΣΙΓΜΑ', 'ΞΕΝΟΣ', 'ΗΛΙΟΣ', 'Αθήνα', 'Ελλάδα', 'ΛΟΓΟΣ', 'ΚΟΣΜΟΣ', 'ΝΟΜΟΣ', 'ΘΕΟΣ', 'łódź', 'straße', 'café', 'paral·lel', 'œuvre', '回执', 'բարև', 'пробе', 'ɢꜗʇɘþʋɪɔʟɐʇɪɔŋ'):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_unicode_version_drift_guard(self):
        # 邮箱意见P6 Cn 漂移守卫：Cn 集随 Python Unicode 版本变，
        # 版本一变本测试响亮失败，须重审 Cn/同形字口径后才更新期望，
        # 不许静默漂移。样本：0378 仍 Cn（删）、E000 Co 不删、
        # 11B00 在 Unicode 15 已分配（不删）。
        import unicodedata
        self.assertEqual(
            unicodedata.unidata_version, "15.0.0",
            "Unicode 版本已变：重审 Cn 隐形集与同形字表后更新本期望")
        self.assertEqual(unicodedata.category("\u0378"), "Cn")
        self.assertTrue(score_ledger._is_invisible("\u0378"))
        self.assertFalse(score_ledger._is_invisible("\ue000"))
        self.assertFalse(score_ledger._is_invisible("\U00011b00"))

    def test_normal_text_not_hurt_by_invisible_strip(self):
        # 不误伤：组合音标/中文/emoji 的真 done 仍 +5，不被误判探针
        for k in ("receipt", "rece\u0301ipt", "回执", "receipt-\u2764\ufe0f",
                  "cafe\u0301", "h\u00f4tel"):
            points, *_ = score_ledger.score_one(
                {"kind": k, "result": "done", "review": "pass",
                 "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, repr(k))

    def test_probe_false_marks_still_score(self):
        # 归一化不过宽：probe=False/"false"/0 的真 done 仍计分
        for v in (False, "false", 0, None):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "probe": v, "result": "done",
                 "review": "pass", "evidence": ["README.md"]}, ROOT)
            self.assertEqual(points, 5, v)

    def test_unfinished_scores_zero(self):
        for result in ("", "running", "pending", "failed"):
            points, *_ = score_ledger.score_one(
                {"kind": "receipt", "result": result}, ROOT)
            self.assertEqual(points, 0, result)

    def test_real_done_still_scores(self):
        points, *_ = score_ledger.score_one(
            {"kind": "receipt", "result": "done", "review": "pass",
             "evidence": ["README.md"]}, ROOT)
        self.assertEqual(points, 5)


class TestInstitutionBehavior(unittest.TestCase):
    def test_rejection_without_reason_raises(self):
        with self.assertRaises(ValueError):
            sansheng.transition({"stage": "review"}, "planning")
        with self.assertRaises(ValueError):
            sansheng.transition({"stage": "review"}, "planning", reason="  ")

    def test_stuck_over_30min_patrol_nudges(self):
        now = datetime.now(timezone.utc)
        tasks = [{"title": "卡", "stage": "executing",
                  "lastActivityAt": (now - timedelta(minutes=31)).isoformat()},
                 {"title": "活", "stage": "executing",
                  "lastActivityAt": (now - timedelta(minutes=29)).isoformat()}]
        notes = sansheng.butler_patrol(tasks, now=now)
        self.assertEqual([(n["task"], n["kind"]) for n in notes],
                         [("卡", "stuck")])
        self.assertEqual(sansheng.STUCK_MIN, 30)

    def test_snapshot_carries_stale_threshold(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            snap = sansheng.snapshot(d)
        # P4：600=生产周期 120s×5（live_producers_loop INTERVAL）
        self.assertEqual(snap["staleAfterSec"], 600)
        self.assertTrue(snap["generatedAt"])


if __name__ == "__main__":
    unittest.main()
