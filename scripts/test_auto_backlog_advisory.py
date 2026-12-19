#!/usr/bin/env python3
"""auto_backlog issue-check 词法 advisory 接线测试（DeepSeek编码3）。

覆盖：正常/数组 evidence/result 变体/畸形/模块缺失降级/生产回执
抽样不误拦 + CLI 三态 exit 不被 advisory 改变。权威判定仍
check_receipt_doc，advisory 只附加字段。
跑法：python3 scripts/test_auto_backlog_advisory.py
生产抽样：扫仓库 receipts/ 与 workspace/frontend-20261218/receipts/
（克隆仓可能为空，sampled=0 时明标打印、不构成抽样证据、不冒充
已抽样/不假绿已闭环，合成例照跑）。
"""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import auto_backlog as ab  # noqa: E402

NOW = datetime(2026, 12, 19, 22, 0, tzinfo=timezone(timedelta(hours=8)))


def receipt(**kw):
    d = {"schema": "console-receipt/v1", "task_id": "AUTO-a",
         "seat": "xingbu", "result": "pass",
         "at": "2026-12-19T21:00:00+08:00", "evidence": ["x.md"]}
    d.update(kw)
    return d


class AdvisoryTest(unittest.TestCase):
    def adv(self, doc, **kw):
        return ab.lexical_advisory(doc, "AUTO-a", "刑部", **kw)

    def test_normal_array_evidence_ok(self):
        a = self.adv(receipt(evidence=["x.md", "docs/y.md"]))
        self.assertEqual(a["status"], "ok")
        self.assertTrue(a["advisory_only"])
        self.assertEqual(a["authoritative"], "issue-check")
        self.assertEqual(a["warnings"], [])

    def test_result_variants_mapped_ok(self):
        for v in ("pass", "passed", "通过", "无条件通过", " PASS ",
                  "conditional", "conditional_pass", "conditional-pass",
                  "有条件通过", "reject", "rejected", "封驳", "封驳返工",
                  "不通过", "拒绝", "不予通过"):
            self.assertEqual(self.adv(receipt(result=v))["status"], "ok", v)

    def test_unknown_and_long_result_warn_only(self):
        for v in ("done", "partial", "有条件通过（1条）",
                  "pass: 通过——限定", "x" * 500):
            a = self.adv(receipt(result=v))
            self.assertEqual(a["status"], "warnings", v[:20])
            self.assertTrue(any("result" in w for w in a["warnings"]))

    def test_string_evidence_warns_not_ok(self):
        a = self.adv(receipt(evidence="x.md"))
        self.assertEqual(a["status"], "warnings")
        self.assertTrue(any("字符串" in w for w in a["warnings"]))

    def test_malformed_no_crash(self):
        for doc in (None, [], "x", 1, {}, receipt(evidence={"a": 1}),
                    receipt(evidence=[1, None, ["x"]]),
                    receipt(result=None), receipt(result=["pass"]),
                    receipt(schema="other/v9"), receipt(evidence=[])):
            a = self.adv(doc)
            self.assertIn(a["status"], ("warnings", "degraded"), doc)
            json.dumps(a, ensure_ascii=False)  # 字段可 JSON 序列化

    def test_module_missing_and_contract_break_degraded(self):
        def boom():
            raise ImportError("simulated missing module")
        self.assertEqual(self.adv(receipt(), _loader=boom)["status"],
                         "degraded")
        self.assertEqual(
            self.adv(receipt(), _check_fn=lambda *a: None)["status"],
            "degraded")
        self.assertEqual(
            self.adv(receipt(), _check_fn=lambda *a: [1])["status"],
            "degraded")

        def raiser(*a):
            raise RuntimeError("boom")
        self.assertEqual(self.adv(receipt(), _check_fn=raiser)["status"],
                         "degraded")

    def test_systemexit_from_check_fn_and_loader_degraded(self):
        for code in (0, 1):
            def ex(*a, code=code):
                raise SystemExit(code)
            a = self.adv(receipt(), _check_fn=ex)
            self.assertEqual(a["status"], "degraded", f"check_fn {code}")
            self.assertTrue(any("SystemExit" in w for w in a["warnings"]))
            a = self.adv(receipt(), _loader=ex)
            self.assertEqual(a["status"], "degraded", f"loader {code}")
            self.assertTrue(any("SystemExit" in w for w in a["warnings"]))

    def test_keyboardinterrupt_not_swallowed(self):
        def ki(*a):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.adv(receipt(), _check_fn=ki)
        with self.assertRaises(KeyboardInterrupt):
            self.adv(receipt(), _loader=ki)
        with mock.patch.object(ab, "lexical_advisory",
                               side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                ab._advisory_or_degraded(receipt(), "AUTO-a", "刑部")

    def test_advisory_or_degraded_catches_systemexit(self):
        for code in (0, 1):
            with mock.patch.object(ab, "lexical_advisory",
                                   side_effect=SystemExit(code)):
                a = ab._advisory_or_degraded(receipt(), "AUTO-a", "刑部")
            self.assertEqual(a["status"], "degraded")

    def test_malicious_module_systemexit_degraded_and_cached(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shutil.copy2(HERE / "auto_backlog.py", root / "auto_backlog.py")
            (root / "deepseek_hardened_checks.py").write_text(
                "raise SystemExit(1)\n", encoding="utf-8")
            (root / "x.md").write_text("证据", encoding="utf-8")
            led = root / "led.json"
            led.write_text(json.dumps({"meta": {"version": 1}, "commitments": [
                {"id": "AUTO-a", "负责席": "工部一席", "审查席": "刑部",
                 "状态": "阻塞"}]}), encoding="utf-8")
            rec = root / "r.json"
            rec.write_text(json.dumps(receipt()), encoding="utf-8")
            base = [sys.executable, str(root / "auto_backlog.py"),
                    "issue-check", str(rec), "--commitment-id", "AUTO-a",
                    "--ledger", str(led), "--workspace-root", td,
                    "--repo-root", td, "--json"]
            js = subprocess.run(base, capture_output=True, text=True)
            self.assertEqual(js.returncode, 0, js.stderr)
            payload = json.loads(js.stdout)
            self.assertTrue(payload["ok"])
            adv = payload["lexical_advisory"]
            self.assertEqual(adv["status"], "degraded")
            self.assertTrue(any("SystemExit" in w for w in adv["warnings"]))
            # 同进程内首次加载失败后缓存 False，第二次仍 degraded 不重试崩
            probe = (
                "import json, sys\n"
                "sys.path.insert(0, %r)\n"
                "import auto_backlog as ab\n"
                "doc = json.loads(open(%r, encoding='utf-8').read())\n"
                "a1 = ab.lexical_advisory(doc, 'AUTO-a', '刑部')\n"
                "cached = ab._advisory_check_fn is False\n"
                "a2 = ab.lexical_advisory(doc, 'AUTO-a', '刑部')\n"
                "print(json.dumps({'a1': a1, 'a2': a2, 'cached': cached}))\n"
                % (str(root), str(rec))
            )
            r = subprocess.run([sys.executable, "-c", probe],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["a1"]["status"], "degraded")
            self.assertEqual(data["a2"]["status"], "degraded")
            self.assertTrue(data["cached"])

    def test_three_shapes_malicious_mutation_original_unchanged(self):
        cases = [
            ("dict evidence", receipt(evidence={"nested": {"xs": [1]}}),
             lambda p: p["evidence"]["nested"]["xs"].append(2)),
            ("list result",
             receipt(result=["pass", {"nested": {"xs": [1]}}]),
             lambda p: (p["result"][1]["nested"]["xs"].append(2),
                        p["result"].append("hacked"))),
            ("dict schema",
             receipt(schema={"v": ["console-receipt/v1"],
                             "nested": {"xs": [1]}}),
             lambda p: (p["schema"]["nested"]["xs"].append(2),
                        p["schema"]["v"].append("hacked"))),
        ]
        for name, doc, mutate in cases:
            with self.subTest(name=name):
                before = copy.deepcopy(doc)
                called = []

                def evil(probe, cid, seat, mutate=mutate):
                    called.append(True)
                    mutate(probe)
                    return []

                a = self.adv(doc, _check_fn=evil)
                self.assertTrue(called, name)
                self.assertEqual(doc, before, name)
                self.assertIn(a["status"], ("ok", "warnings", "degraded"))

    def test_probe_string_evidence_wrap_and_list_truncate500(self):
        seen = {}

        def spy(probe, cid, seat):
            seen["probe"] = copy.deepcopy(probe)
            return []

        a = self.adv(receipt(evidence="x.md"), _check_fn=spy)
        self.assertEqual(a["status"], "warnings")
        self.assertEqual(seen["probe"]["evidence"], ["x.md"])
        seen.clear()
        many = [f"e{i}.md" for i in range(501)]
        a = self.adv(receipt(evidence=many), _check_fn=spy)
        self.assertEqual(a["status"], "ok")
        self.assertEqual(seen["probe"]["evidence"], many[:500])
        self.assertEqual(len(many), 501)
        self.assertTrue(any("500" in n for n in a["notes"]))

    def test_superlong_evidence_component_errors_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "x.md").write_text("证据", encoding="utf-8")
            doc = receipt(evidence=["a" * 5000 + ".md"])
            errs = ab.check_receipt_doc(
                doc, "AUTO-a", "刑部", "工部一席", now=NOW,
                workspace_root=td, repo_root=td)
            self.assertTrue(errs)
            self.assertTrue(any("evidence" in e for e in errs))

    def test_evidence_exists_oserror_valueerror_as_missing(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "x.md").write_text("证据", encoding="utf-8")
            for exc in (OSError("too long"), ValueError("bad path")):
                with mock.patch.object(Path, "exists", side_effect=exc):
                    errs = ab.check_receipt_doc(
                        receipt(evidence=["x.md"]), "AUTO-a", "刑部",
                        "工部一席", now=NOW, workspace_root=td, repo_root=td)
                self.assertTrue(errs, type(exc).__name__)
                self.assertTrue(any("evidence" in e for e in errs))

    def test_doc_and_nested_unchanged_evil_check_fn(self):
        doc = receipt(evidence=[{"nested": [1]}])

        def evil(probe, cid, seat):
            probe["result"] = "hacked"
            probe["evidence"].append("hacked.md")
            probe["evidence"][0]["nested"].append(2)
            return []
        before = copy.deepcopy(doc)
        self.adv(doc, _check_fn=evil)
        self.assertEqual(doc, before)

    def test_advisory_never_changes_authoritative(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "x.md").write_text("证据", encoding="utf-8")
            for doc in (receipt(), receipt(result="done"),
                        receipt(result="conditional_pass"),
                        receipt(evidence="x.md"),
                        receipt(evidence=["nope/missing.md"])):
                before = ab.check_receipt_doc(
                    doc, "AUTO-a", "刑部", "工部一席", now=NOW,
                    workspace_root=td, repo_root=td)
                self.adv(doc)
                after = ab.check_receipt_doc(
                    doc, "AUTO-a", "刑部", "工部一席", now=NOW,
                    workspace_root=td, repo_root=td)
                self.assertEqual(before, after, doc.get("result"))


    def test_malicious_module_systemexit0_exit_unchanged(self):
        # 四形之恶意模块：顶层/check_receipt 抛 SystemExit(0) 不得翻转权威
        for mod_src in ("raise SystemExit(0)\n",
                        "def check_receipt(*a):\n    raise SystemExit(0)\n"):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                shutil.copy2(HERE / "auto_backlog.py", root / "auto_backlog.py")
                (root / "deepseek_hardened_checks.py").write_text(
                    mod_src, encoding="utf-8")
                (root / "x.md").write_text("证据", encoding="utf-8")
                led = root / "led.json"
                led.write_text(json.dumps({"meta": {"version": 1},
                    "commitments": [{"id": "AUTO-a", "负责席": "工部一席",
                                     "审查席": "刑部", "状态": "阻塞"}]}),
                    encoding="utf-8")
                for doc, want in ((receipt(), 0),
                                  (receipt(evidence=["nope/missing.md"]), 1)):
                    rec = root / "r.json"
                    rec.write_text(json.dumps(doc), encoding="utf-8")
                    r = subprocess.run(
                        [sys.executable, str(root / "auto_backlog.py"),
                         "issue-check", str(rec), "--commitment-id", "AUTO-a",
                         "--ledger", str(led), "--workspace-root", td,
                         "--repo-root", td, "--json"],
                        capture_output=True, text=True)
                    self.assertEqual(r.returncode, want, (mod_src, r.stdout))
                    payload = json.loads(r.stdout)
                    self.assertEqual(payload["ok"], want == 0)
                    self.assertEqual(
                        payload["lexical_advisory"]["status"], "degraded")

    def test_superlong_evidence_cli_exit1_and_triage_no_crash(self):
        long_ev = "自由文本" * 200 + ".md"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "x.md").write_text("证据", encoding="utf-8")
            led = root / "led.json"
            led.write_text(json.dumps({"meta": {"version": 1},
                "commitments": [{"id": "AUTO-a", "负责席": "工部一席",
                                 "审查席": "刑部", "状态": "阻塞",
                                 "登记id": "a"}]}), encoding="utf-8")
            rec = root / "r.json"
            rec.write_text(json.dumps(receipt(evidence=[long_ev])),
                           encoding="utf-8")
            r = subprocess.run(
                [sys.executable, str(HERE / "auto_backlog.py"),
                 "issue-check", str(rec), "--commitment-id", "AUTO-a",
                 "--ledger", str(led), "--workspace-root", td,
                 "--repo-root", td, "--json"],
                capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            payload = json.loads(r.stdout)
            self.assertFalse(payload["ok"])
            self.assertTrue(any("evidence" in e for e in payload["errors"]))
            wk = root / "wk.json"
            wk.write_text(json.dumps({"workers": [
                {"id": "a", "finishedAt": "2026-12-19T20:00:00+08:00"}]}),
                encoding="utf-8")
            rd = root / "receipts"; rd.mkdir()
            (rd / "r-a.json").write_text(
                json.dumps(receipt(evidence=[long_ev])), encoding="utf-8")
            out = ab.triage(str(led), str(wk), [str(rd)], now=NOW,
                            workspace_root=td, repo_root=td)
            self.assertEqual(out["counts"]["ready_adjudicate"], 0)


class CliTest(unittest.TestCase):
    def run_cli(self, doc):
        td = tempfile.mkdtemp()
        root = Path(td)
        (root / "x.md").write_text("证据", encoding="utf-8")
        led = root / "led.json"
        led.write_text(json.dumps({"meta": {"version": 1}, "commitments": [
            {"id": "AUTO-a", "负责席": "工部一席", "审查席": "刑部",
             "状态": "阻塞"}]}), encoding="utf-8")
        rec = root / "r.json"
        rec.write_text(json.dumps(doc), encoding="utf-8")
        base = [sys.executable, str(HERE / "auto_backlog.py"),
                "issue-check", str(rec), "--commitment-id", "AUTO-a",
                "--ledger", str(led), "--workspace-root", td,
                "--repo-root", td]
        text = subprocess.run(base, capture_output=True, text=True)
        js = subprocess.run(base + ["--json"], capture_output=True,
                            text=True)
        return text, js

    def test_cli_ok_variant_exit0(self):
        text, js = self.run_cli(receipt(result="conditional_pass"))
        self.assertEqual(text.returncode, 0)
        self.assertIn("[advisory词法核对·非批准] status=ok", text.stderr)
        payload = json.loads(js.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["lexical_advisory"]["status"], "ok")
        self.assertEqual(js.stderr, "")

    def test_cli_advisory_warning_still_exit0(self):
        # result=done 权威只要求非空 -> exit0，advisory 警告不误拦
        text, js = self.run_cli(receipt(result="done"))
        self.assertEqual(text.returncode, 0)
        payload = json.loads(js.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["lexical_advisory"]["status"], "warnings")

    def test_cli_authoritative_fail_advisory_ok_exit1(self):
        # evidence 词法合法但不实存 -> 权威 exit1，advisory ok 不放行
        text, js = self.run_cli(receipt(evidence=["nope/missing.md"]))
        self.assertEqual(text.returncode, 1)
        payload = json.loads(js.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["lexical_advisory"]["status"], "ok")


class ProductionSampleTest(unittest.TestCase):
    def test_production_receipts_advisory_never_crashes_or_blocks(self):
        roots = [HERE.parent / "receipts",
                 HERE.parent.parent / "frontend-20261218" / "receipts"]
        sampled = ok = warnings = degraded = 0
        for root in roots:
            if not root.is_dir():
                continue
            for f in sorted(root.glob("*.json")):
                try:
                    doc = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(doc, dict):
                    continue
                sampled += 1
                before = copy.deepcopy(doc)
                a = ab.lexical_advisory(
                    doc, str(doc.get("task_id") or "AUTO-sample"),
                    doc.get("seat") or doc.get("reviewer") or "刑部")
                self.assertIn(a["status"], ("ok", "warnings", "degraded"))
                self.assertEqual(doc, before)
                ok += a["status"] == "ok"
                warnings += a["status"] == "warnings"
                degraded += a["status"] == "degraded"
        print(f"production sample: sampled={sampled} ok={ok} "
              f"warnings={warnings} degraded={degraded}"
              + ("（sampled=0：无生产回执，不构成抽样证据，未抽样不冒充）"
               if sampled == 0 else ""))
        self.assertEqual(degraded, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
