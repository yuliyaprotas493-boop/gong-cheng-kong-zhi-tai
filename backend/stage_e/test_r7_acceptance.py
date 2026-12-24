"""Stage E Closure · Track 2 真实验收单测（无模型调用，零费用）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from stage_e import acceptance as acc  # noqa: E402

GOAL_CHAIN = (
    "编写一个 Python 命令行工具 chain_tool.py，用于校验和修复 JSONL 哈希链。\n"
    "1) python3 chain_tool.py verify <file.jsonl>：链完整时退出码 0；出错行及其后受影响的行都应报告。\n"
    "2) python3 chain_tool.py repair <in.jsonl> <out.jsonl>：写出一条合法链。\n"
    "最终交付文件名必须是 chain_tool.py。"
)
GOOD_PY = "import sys\n\ndef main():\n    return 0\n\nif __name__ == '__main__':\n    sys.exit(main())\n"


class AcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cdir = Path(self.tmp.name) / "candidate"
        self.cdir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        (self.cdir / name).write_text(text, encoding="utf-8")

    def test_extract_chain_goal(self):
        reqs = acc.extract_goal_requirements(GOAL_CHAIN)
        ids = [r["id"] for r in reqs]
        self.assertIn("deliverable:chain_tool.py", ids)
        self.assertIn("cli:chain_tool.py:verify", ids)
        self.assertIn("cli:chain_tool.py:repair", ids)
        self.assertFalse([i for i in ids if "file.jsonl" in i or "in.jsonl" in i])
        self.assertTrue(any("其后受影响的行" in r["description"] for r in reqs))
        for r in reqs:
            for k in ("id", "description", "kind", "evidenceRequired", "checkSpec"):
                self.assertIn(k, r)

    def test_extract_json_keys_and_answer(self):
        reqs = acc.extract_goal_requirements(
            "工作区有 ledger_part1.jsonl。请输出 reconciliation_report.json。最终交付文件 reconciliation_report.json "
            "必须精确包含上述 2 个顶层键：total_raw_records, valid_event_count。")
        ids = {r["id"]: r for r in reqs}
        self.assertIn("deliverable:reconciliation_report.json", ids)
        self.assertNotIn("deliverable:ledger_part1.jsonl", ids)
        self.assertEqual(ids["json_fields:reconciliation_report.json"]["checkSpec"]["requiredKeys"],
                         ["total_raw_records", "valid_event_count"])
        self.assertTrue(ids["json_fields:reconciliation_report.json"]["checkSpec"]["exact"])
        ans = acc.extract_goal_requirements("用一句话解释什么是哈希链")
        self.assertEqual([r["kind"] for r in ans], ["non_empty_answer"])

    def test_explicit_requirements_normalized(self):
        reqs = acc.extract_goal_requirements("x", [{"id": "req-1", "description": "d", "kind": "file_exists",
                                                    "path": "a.txt"}])
        r = next(x for x in reqs if x["id"] == "req-1")
        self.assertEqual(r["checkSpec"]["path"], "a.txt")
        self.assertEqual(r["source"], "explicit")

    def test_missing_deliverable_failed_despite_success_summary(self):
        res = acc.evaluate_candidate_acceptance(self.cdir, goal_text=GOAL_CHAIN, summary="全部完成，测试全部通过")
        self.assertEqual(res["overallStatus"], "failed")
        self.assertFalse(res["canCommit"])
        self.assertFalse(res["taskPassed"])
        self.assertEqual(res["recommendedStatus"], "blocked")
        st = {r["id"]: r["status"] for r in res["requirements"]}
        self.assertEqual(st["deliverable:chain_tool.py"], "failed")

    def test_py_syntax_error_failed(self):
        self.write("chain_tool.py", "def broken(:\n    pass\n")
        res = acc.evaluate_candidate_acceptance(self.cdir, goal_text=GOAL_CHAIN, summary="成功")
        self.assertEqual(res["overallStatus"], "failed")
        ev = next(r for r in res["requirements"] if r["id"] == "deliverable:chain_tool.py")
        self.assertEqual(ev["status"], "failed")
        self.assertIn("SyntaxError", ev["evidence"])

    def test_unknown_never_passes_gate(self):
        self.write("chain_tool.py", GOOD_PY)
        res = acc.evaluate_candidate_acceptance(
            self.cdir, goal_text=GOAL_CHAIN, summary="done",
            sandbox_runs=[{"id": "env-1", "command": "python3 -m py_compile chain_tool.py", "status": "succeeded",
                           "exitCode": 0}])
        self.assertEqual(res["overallStatus"], "unknown")
        self.assertFalse(res["canCommit"])
        self.assertEqual(res["recommendedStatus"], "needs_reconcile")
        self.assertGreater(res["counts"]["unknown"], 0)
        self.assertEqual(res["counts"]["failed"], 0)

    def test_all_passed_can_commit(self):
        self.write("chain_tool.py", GOOD_PY)
        reqs = [
            {"id": "req-1", "kind": "file_exists", "path": "chain_tool.py"},
            {"id": "req-2", "kind": "command_exit_zero", "command": "python3 acceptance_check.py",
             "stdoutContains": "ALL OK"},
            {"id": "req-3", "kind": "pattern_match", "path": "chain_tool.py", "pattern": "def main"},
        ]
        calls = []

        def fake_sandbox(cmd, timeout):
            calls.append(cmd)
            return {"status": "succeeded", "exitCode": 0, "stdout": "ALL OK\n"}

        res = acc.evaluate_candidate_acceptance(self.cdir, reqs, deliverables=["chain_tool.py"], summary="ok",
                                                sandbox_runs=[], run_sandbox_fn=fake_sandbox)
        self.assertEqual(calls, ["python3 acceptance_check.py"])
        self.assertEqual(res["overallStatus"], "passed")
        self.assertTrue(res["canCommit"])
        self.assertTrue(res["taskPassed"])
        self.assertEqual(res["recommendedStatus"], "completed")

    def test_command_failure_timeout_and_missing_runner(self):
        self.write("a.txt", "x")
        base = [{"id": "f", "kind": "file_exists", "path": "a.txt"}]
        cmd = {"id": "c", "kind": "command_exit_zero", "command": "python3 t.py"}
        failed = acc.evaluate_candidate_acceptance(
            self.cdir, base + [cmd], sandbox_runs=[{"command": "python3 t.py", "status": "failed", "exitCode": 1}])
        self.assertEqual(failed["overallStatus"], "failed")
        to = acc.evaluate_candidate_acceptance(
            self.cdir, base + [cmd], run_sandbox_fn=lambda c, t: {"status": "timeout", "exitCode": None})
        self.assertEqual(to["overallStatus"], "unknown")
        self.assertFalse(to["canCommit"])
        none = acc.evaluate_candidate_acceptance(self.cdir, base + [cmd])
        self.assertEqual(none["overallStatus"], "unknown")
        boom = acc.evaluate_candidate_acceptance(
            self.cdir, base + [cmd], run_sandbox_fn=lambda c, t: (_ for _ in ()).throw(OSError("no bwrap")))
        self.assertEqual(boom["overallStatus"], "unknown")

    def test_json_fields_and_answer(self):
        self.write("r.json", json.dumps({"a": 1}))
        reqs = [{"id": "j", "kind": "json_fields", "path": "r.json", "requiredKeys": ["a", "b"]}]
        self.assertEqual(acc.evaluate_candidate_acceptance(self.cdir, reqs)["overallStatus"], "failed")
        self.write("r.json", "{bad")
        self.assertEqual(acc.evaluate_candidate_acceptance(self.cdir, reqs)["overallStatus"], "failed")
        self.write("r.json", json.dumps({"a": 1, "b": 2}))
        self.assertEqual(acc.evaluate_candidate_acceptance(self.cdir, reqs)["overallStatus"], "passed")
        ans = [{"id": "s", "kind": "non_empty_answer"}]
        self.assertTrue(acc.evaluate_candidate_acceptance(self.cdir, ans, summary="answer")["canCommit"])
        self.assertEqual(acc.evaluate_candidate_acceptance(self.cdir, ans, summary="  ")["overallStatus"], "failed")
        self.assertEqual(acc.evaluate_candidate_acceptance(self.cdir, [])["overallStatus"], "unknown")

    def test_behavior_covered_by_tagged_run_and_declared_missing(self):
        self.write("chain_tool.py", GOOD_PY)
        reqs = acc.extract_goal_requirements(GOAL_CHAIN)
        runs = [{"id": "env-9", "command": "python3 check_all.py", "status": "succeeded", "exitCode": 0,
                 "covers": [r["id"] for r in reqs]}]
        ok = acc.evaluate_candidate_acceptance(self.cdir, reqs, sandbox_runs=runs)
        self.assertEqual(ok["overallStatus"], "passed")
        bad = acc.evaluate_candidate_acceptance(self.cdir, reqs, sandbox_runs=runs, deliverables=["ghost.txt"])
        self.assertEqual(bad["overallStatus"], "failed")
        runs_fail = [dict(runs[0], exitCode=1, status="failed")]
        self.assertEqual(acc.evaluate_candidate_acceptance(self.cdir, reqs, sandbox_runs=runs_fail)["overallStatus"],
                         "failed")

    def test_stop_loss_on_max_repairs(self):
        h = [{"failureSignature": s, "requirements": [{"id": "x", "status": "failed", "evidence": s}]}
             for s in ("a", "b", "c")]
        self.assertFalse(acc.should_stop_loss(h[:2])["stop_loss"])
        r = acc.should_stop_loss(h, max_repairs=2)
        self.assertTrue(r["stop_loss"])
        self.assertTrue(r["reason"].startswith("max_repairs_reached"))
        self.assertEqual(len(r["failureEvidence"]), 3)

    def test_stop_loss_on_repeated_signature(self):
        self.write("chain_tool.py", "def broken(:\n")
        a1 = acc.evaluate_candidate_acceptance(self.cdir, goal_text=GOAL_CHAIN)
        a2 = acc.evaluate_candidate_acceptance(self.cdir, goal_text=GOAL_CHAIN)
        self.assertEqual(a1["failureSignature"], a2["failureSignature"])
        r = acc.should_stop_loss([a1, a2], max_repairs=5)
        self.assertTrue(r["stop_loss"])
        self.assertIn("repeated_failure_signature", r["reason"])
        self.assertEqual(len(r["failureEvidence"]), 2)
        self.assertFalse(acc.should_stop_loss([a1])["stop_loss"])
        passed = {"overallStatus": "passed"}
        self.assertFalse(acc.should_stop_loss([a1, passed])["stop_loss"])

    def test_line_budget(self):
        for name in ("acceptance.py", "test_r7_acceptance.py"):
            self.assertLessEqual(len((HERE / name).read_text("utf-8").splitlines()), 400, name)


if __name__ == "__main__":
    unittest.main()
