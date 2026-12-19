#!/usr/bin/env python3
"""eval_anchor_audit 单测：脆弱锚点点名、变异探针、eval-run 警告不改判定。"""
import gc
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_anchor_audit as audit

SCRIPT = Path(__file__).resolve().parent / "eval_anchor_audit.py"
LEARNING = Path(__file__).resolve().parent / "learning_loop.py"


def case(cid, target, patterns):
    return {"id": cid, "check_type": "file_contains",
            "target_file": target, "patterns": patterns}


class ClassifyTest(unittest.TestCase):
    def verdict(self, text, suffix, pattern):
        return audit.classify_pattern(text, suffix, pattern)[0]

    def test_docstring_only_fragile(self):
        text = '"""锚点词甲在此。"""\nx = 1\n'
        self.assertEqual(self.verdict(text, ".py", "锚点词甲"), "fragile")

    def test_comment_only_fragile(self):
        text = "# 锚点词乙\nx = 1\n"
        self.assertEqual(self.verdict(text, ".py", "锚点词乙"), "fragile")

    def test_function_docstring_fragile(self):
        text = 'def f():\n    """锚点词丙"""\n    return 1\n'
        self.assertEqual(self.verdict(text, ".py", "锚点词丙"), "fragile")

    def test_string_literal_strong(self):
        text = '"""说明"""\nMSG = "锚点词丁"\n'
        self.assertEqual(self.verdict(text, ".py", "锚点词丁"), "strong")

    def test_code_identifier_strong(self):
        text = "anchor_word = 1\nprint(anchor_word)\n"
        self.assertEqual(self.verdict(text, ".py", "anchor_word"), "strong")

    def test_docstring_plus_string_strong(self):
        text = '"""锚点词戊"""\nMSG = "锚点词戊"\n'
        self.assertEqual(self.verdict(text, ".py", "锚点词戊"), "strong")

    def test_missing(self):
        self.assertEqual(self.verdict("x = 1\n", ".py", "不存在词"),
                         "missing")

    def test_chinese_before_anchor_no_offset_drift(self):
        # ast 字节列 vs tokenize 字符列：中文前缀后 docstring 仍须判准
        text = '"""中文中文中文锚点词己"""\nMSG = "别的"\n'
        v, occ, _ = audit.classify_pattern(text, ".py", "锚点词己")
        self.assertEqual(v, "fragile")
        self.assertEqual(occ[0]["category"], "docstring")

    def test_markdown_document_strong(self):
        self.assertEqual(self.verdict("# 标题锚点词庚\n", ".md", "锚点词庚"),
                         "strong")

    def test_tsx_comment_fragile_code_strong(self):
        self.assertEqual(
            self.verdict("// 锚点词辛\nconst a = 1;\n", ".tsx", "锚点词辛"),
            "fragile")
        self.assertEqual(
            self.verdict('const s = "锚点词辛";\n', ".tsx", "锚点词辛"),
            "strong")

    def test_syntax_error_parse_error_named(self):
        _, _, err = audit.classify_pattern("def broken(:\n", ".py", "broken")
        self.assertIsNotNone(err)

    # 刑部必改回归：_SPAN_CACHE 曾以 id(text) 为键，text 释放后 id 被
    # 新字符串复用即命中旧 span 双向误判（探针 strong 误判 fragile
    # 297/300、fragile 误判 strong 假绿 3/300）。内容键后双向各
    # 150 次「构造→判定→释放→异类文本复用分配」须零误判。
    # 文本用 join 动态构造防常量折叠/驻留，每轮内容带序号互不相同。
    def _strong_text(self, i):
        return "".join(["MSG_", str(i), ' = "锚点词复用"\n',
                        "# 填充填充填充填充\n"])

    def _fragile_text(self, i):
        return "".join(['"""锚点词复用 ', str(i), '"""\n',
                        "x_", str(i), " = 1\n"])

    def test_cache_id_reuse_fragile_then_strong_no_false_alarm(self):
        for i in range(150):
            text = self._fragile_text(i)
            self.assertEqual(self.verdict(text, ".py", "锚点词复用"),
                             "fragile", f"第{i}轮 fragile 误判")
            del text
            gc.collect()
            text = self._strong_text(i)
            self.assertEqual(self.verdict(text, ".py", "锚点词复用"),
                             "strong", f"第{i}轮 strong 误判 fragile")
            del text
            gc.collect()

    def test_cache_id_reuse_strong_then_fragile_no_false_green(self):
        for i in range(150):
            text = self._strong_text(1000 + i)
            self.assertEqual(self.verdict(text, ".py", "锚点词复用"),
                             "strong", f"第{i}轮 strong 误判")
            del text
            gc.collect()
            text = self._fragile_text(1000 + i)
            self.assertEqual(self.verdict(text, ".py", "锚点词复用"),
                             "fragile", f"第{i}轮 fragile 误判 strong 假绿")
            del text
            gc.collect()
        self.assertLessEqual(len(audit._SPAN_CACHE),
                             audit._SPAN_CACHE_MAX)


class AuditCasesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_mutation_code_to_docstring_to_missing(self):
        """变异探针：锚点从代码字符串退到只剩 docstring 再被移走。"""
        target = self.root / "mod.py"
        cases = [case("C1", "mod.py", ["锚点词壬"])]
        target.write_text('MSG = "锚点词壬"\n', encoding="utf-8")
        self.assertEqual(audit.audit_cases(cases, self.root)["summary"]
                         ["fragile"], 0)
        target.write_text('"""锚点词壬（实现已拆走）"""\nx = 1\n',
                          encoding="utf-8")
        rep = audit.audit_cases(cases, self.root)
        self.assertEqual(rep["summary"]["fragile"], 1)
        self.assertEqual(rep["warnings"][0]["case_id"], "C1")
        target.write_text("x = 1\n", encoding="utf-8")
        rep = audit.audit_cases(cases, self.root)
        self.assertEqual(rep["summary"]["missing"], 1)

    def test_giant_target_info_not_fragile(self):
        (self.root / "big.py").write_text(
            'MSG = "锚点词癸"\n' + "x = 1\n" * 2100, encoding="utf-8")
        rep = audit.audit_cases([case("C2", "big.py", ["锚点词癸"])],
                                self.root)
        self.assertEqual(rep["summary"]["giant_target_cases"], 1)
        self.assertEqual(rep["summary"]["fragile"], 0)
        self.assertEqual([w["kind"] for w in rep["warnings"]],
                         ["giant_target"])

    def test_non_contains_cases_skipped(self):
        rep = audit.audit_cases(
            [{"id": "C3", "check_type": "file_not_contains",
              "target_file": "x.py", "patterns": ["y"]}], self.root)
        self.assertEqual(rep["summary"]["file_contains_cases"], 0)

    def test_cli_strict_exit_codes(self):
        (self.root / "mod.py").write_text('"""锚点词子"""\nx = 1\n',
                                          encoding="utf-8")
        cases_path = self.root / "cases.jsonl"
        cases_path.write_text(json.dumps(
            case("C4", "mod.py", ["锚点词子"]), ensure_ascii=False) + "\n",
            encoding="utf-8")
        base = [sys.executable, str(SCRIPT), "--repo-root", str(self.root),
                "--cases", str(cases_path)]
        p = subprocess.run(base, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)  # 默认只报告
        self.assertIn("锚点词子", p.stderr)
        p = subprocess.run(base + ["--strict"], capture_output=True,
                           text=True)
        self.assertEqual(p.returncode, 1)  # strict 报警拦截
        (self.root / "mod.py").write_text('MSG = "锚点词子"\n',
                                          encoding="utf-8")
        p = subprocess.run(base + ["--strict"], capture_output=True,
                           text=True)
        self.assertEqual(p.returncode, 0, p.stderr)


class EvalRunIntegrationTest(unittest.TestCase):
    def test_anchor_warning_without_changing_pass(self):
        """docstring-only 锚点 eval 仍 pass（语义不变）但警告点名。"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "repo"
            store = Path(td) / "store"
            root.mkdir()
            (root / "mod.py").write_text('"""锚点词丑"""\nx = 1\n',
                                         encoding="utf-8")
            base = [sys.executable, str(LEARNING), "--store", str(store),
                    "--repo-root", str(root)]
            p = subprocess.run(base + [
                "eval-add", "--scenario", "锚点退化", "--expected", "含锚点",
                "--check-type", "file_contains", "--target-file", "mod.py",
                "--pattern", "锚点词丑", "--source-event", "变异探针",
                "--author", "gongbu"], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            p = subprocess.run(base + ["eval-run"], capture_output=True,
                               text=True)
            self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
            out = json.loads(p.stdout)
            self.assertEqual(out["passed"], 1)
            self.assertEqual(out["new_failures"], [])
            kinds = [(w["kind"], w["pattern"])
                     for w in out["anchor_warnings"]]
            self.assertIn(("fragile", "锚点词丑"), kinds)
            self.assertIn("锚点词丑", p.stderr)


if __name__ == "__main__":
    unittest.main()
