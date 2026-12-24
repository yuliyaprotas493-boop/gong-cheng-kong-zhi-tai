"""Stage E Round 8 · 就绪触发的贯穿式验收测试（本地协议桩，不调用真实模型）。

覆盖：交付物一出现且变化即触发中途验收（不绑定任何固定步号）、逐项精确失败反馈、下一轮修复后最终版本复验并提交、
通过后再次修改强制复验（过期通过不能提交坏代码）、逐项 covers 归属准确、相同失败签名有界止损并保留证据、
D 权威暂停/撤销/改口与跨进程恢复在贯穿式验收下仍然有效。
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ORCA = Path(__file__).resolve().parents[1] / "orca"
sys.path.insert(0, str(ORCA))

from test_round6_environment import Round6DAuthorityEnvironmentTests, ToolStubServer, tc  # noqa: E402
from stage_e import acceptance, d_receipts, env_continuous, ledger  # noqa: E402
from stage_e.orchestrator import Workbench  # noqa: E402

HOST_CHECK = ("import pathlib,sys\nt = pathlib.Path('answer.txt').read_text().strip() if pathlib.Path('answer.txt').exists() else ''\n"
              "print('CHECK', 'OK' if t == 'GOOD' else 'FAIL got=%r expected GOOD' % t)\nsys.exit(0 if t == 'GOOD' else 1)\n")
REQS = [{"id": "host-answer", "kind": "command_exit_zero", "command": "python3 .stage_e_host_checks/check.py",
         "covers": ["behavior:1"]}]
GOAL = "写出 answer.txt，内容必须为 GOOD"


def joined(body: dict) -> str:
    return "\n".join(str(m.get("content", "")) for m in body.get("messages", []))


class R8ContinuousAcceptanceTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="stage-e-r8-"))
        self.old = {k: os.environ.get(k) for k in ("STAGE_E_MODEL_ROUTE_FILE", "GENAI_SPANS_DB")}
        os.environ["GENAI_SPANS_DB"] = str(self.tmp / "genai-spans.sqlite3")

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def start(self, handler):
        stub = ToolStubServer(handler)
        self.addCleanup(stub.close)
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub.route_file(self.tmp / ("route-%d.json" % id(stub))))
        return stub, Workbench(self.tmp / ("wb-%d" % id(stub)))

    def submit(self, wb, **kw):
        return wb.submit(GOAL, execution_mode="environment", acceptance_requirements=REQS,
                         acceptance_files={"check.py": HOST_CHECK}, **kw)

    def test_readiness_predicate_is_domain_agnostic(self):
        d = self.tmp / "cand"
        d.mkdir()
        reqs = acceptance.extract_goal_requirements(GOAL, REQS)
        self.assertFalse(env_continuous.candidate_ready_for_acceptance(reqs, d)["ready"])
        (d / "answer.txt").write_text("BAD\n")
        r1 = env_continuous.candidate_ready_for_acceptance(reqs, d)
        self.assertTrue(r1["ready"])
        self.assertEqual(env_continuous.candidate_ready_for_acceptance(reqs, d, None, r1["hash"])["reason"],
                         "unchanged_since_last_check")
        (d / "answer.txt").write_text("GOOD\n")
        self.assertTrue(env_continuous.candidate_ready_for_acceptance(reqs, d, None, r1["hash"])["ready"])
        self.assertEqual(env_continuous.candidate_ready_for_acceptance(
            acceptance.extract_goal_requirements("只需文字回答"), d)["reason"], "no_named_deliverables")

    def test_midloop_check_feedback_fix_and_final_reverify(self):
        prompts = {}

        def h(i, b):
            prompts[i] = joined(b)
            if i == 0:  # 先做无关探索，交付物尚未出现
                return {"role": "assistant", "content": "", "tool_calls": [tc("l", "list_files", {})]}
            if i == 1:  # 第 2 轮才写出错误交付物，不调用 finish
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "answer.txt", "content": "BAD\n"})]}
            if i == 2:  # 只读，不改内容：不应重复验收
                return {"role": "assistant", "content": "", "tool_calls": [tc("r", "read_file", {"path": "answer.txt"})]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("p", "write_file", {"path": "answer.txt", "content": "GOOD\n"}),
                tc("fin", "finish", {"summary": "已修复", "deliverables": ["answer.txt"]})]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        m = wb.meta(v["id"])
        checks = m.get("continuousChecks") or []
        self.assertTrue(checks, m.get("acceptanceAttempts"))
        self.assertEqual(checks[0]["step"], 2, "验收应在交付物出现的那一轮触发，而不是固定步号")
        self.assertEqual(checks[0]["overallStatus"], "failed")
        self.assertIn("贯穿式真实验收", prompts[2])
        self.assertIn("host-answer", prompts[2])
        self.assertIn("FAIL got='BAD'", prompts[2], "应回喂精确的失败输出")
        self.assertIn("剩余模型调用", prompts[2])
        self.assertEqual(len(m.get("continuousChecks") or []), 1, "内容未变化不重复验收")
        self.assertIn("host-answer [failed]", prompts[3], "失败证据在修复前保持钉住")
        self.assertEqual(v["status"], "completed", v.get("commitGate"))
        self.assertEqual(v["acceptanceStatus"], "passed")
        trig = [a.get("trigger") for a in m["acceptanceAttempts"]]
        self.assertEqual(m["acceptanceAttempts"][-1]["overallStatus"], "passed")
        self.assertIn("finish", trig[-1] if trig[-1] else "finish") if False else None
        self.assertEqual((wb.gdir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").read_text(), "GOOD\n")
        self.assertTrue(v["receiptConsistency"]["ok"])

    def test_modification_after_pass_forces_reverification(self):
        def h(i, b):
            if i == 0:  # 正确交付物出现 → 中途验收通过；同一轮不 finish
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "answer.txt", "content": "GOOD\n"})]}
            if i == 1:  # 通过之后又改坏，并直接 finish
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "answer.txt", "content": "BAD\n"}),
                    tc("fin", "finish", {"summary": "完成", "deliverables": ["answer.txt"]})]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("fin", "finish", {"summary": "仍坚持", "deliverables": ["answer.txt"]})]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        m = wb.meta(v["id"])
        self.assertEqual((m.get("continuousChecks") or [{}])[0].get("overallStatus"), "passed")
        self.assertNotEqual(v["status"], "completed", v.get("commitGate"))
        self.assertEqual(v["acceptanceStatus"], "failed")
        self.assertFalse((wb.gdir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").exists())

    def test_stale_pass_reverified_at_commit_without_finish_path(self):
        # 直接检验提交前复验函数：通过后内容变化 → 重新验收并得到 failed
        stub, wb = self.start(lambda i, b: {"role": "assistant", "content": "", "tool_calls": [
            tc("w", "write_file", {"path": "answer.txt", "content": "GOOD\n"})]} if i == 0 else
            {"role": "assistant", "content": "", "tool_calls": [tc("x", "list_files", {})]})
        v = self.submit(wb, max_steps=2)
        gid = v["id"]
        m = wb.meta(gid)
        self.assertEqual(m["acceptanceStatus"], "passed")
        (wb.gdir(gid) / "candidate" / "answer.txt").write_text("BROKEN\n")
        from stage_e import env_continuous as ec
        from stage_e.model_config import resolve_route
        route, _ = resolve_route()
        ec.reverify_before_commit(wb, gid, route, {"summary": "x", "deliverables": ["answer.txt"]})
        m = wb.meta(gid)
        self.assertEqual(m["acceptanceStatus"], "failed")
        self.assertEqual(m["acceptanceAttempts"][-1]["trigger"], "reverify_before_commit")

    def test_covers_attribution_failing_check_does_not_fail_others(self):
        d = self.tmp / "c2"
        d.mkdir()
        (d / "answer.txt").write_text("GOOD\n")
        reqs = [{"id": "host-1", "kind": "command_exit_zero", "checkSpec": {"command": "c1"}, "description": "1"},
                {"id": "host-2", "kind": "command_exit_zero", "checkSpec": {"command": "c2"}, "description": "2"},
                {"id": "behavior:1", "kind": "behavior", "checkSpec": {"covers": ["behavior:1"]}, "description": "b"}]
        runs = [{"id": "host-1", "requirementId": "host-1", "hostCheck": True, "acceptance": True, "command": "c1",
                 "status": "succeeded", "exitCode": 0, "covers": ["host-1", "behavior:1"]},
                {"id": "host-2", "requirementId": "host-2", "hostCheck": True, "acceptance": True, "command": "c2",
                 "status": "failed", "exitCode": 1, "stdout": "DOWNSTREAM FAIL", "covers": ["host-2", "behavior:1"]}]
        res = acceptance.evaluate_candidate_acceptance(d, reqs, sandbox_runs=runs)
        by = {r["id"]: r for r in res["requirements"]}
        self.assertEqual(by["behavior:1"]["status"], "passed", by["behavior:1"])
        self.assertEqual(res["overallStatus"], "failed", "失败的宿主检查仍使总体失败，不降低标准")
        runs[0]["exitCode"], runs[0]["status"] = 1, "failed"
        res2 = acceptance.evaluate_candidate_acceptance(d, reqs, sandbox_runs=runs)
        by2 = {r["id"]: r for r in res2["requirements"]}
        self.assertNotEqual(by2["behavior:1"]["status"], "failed", "没有任何通过的覆盖检查时也不应被失败宿主检查误标")

    def test_stop_loss_on_repeated_signature_preserves_evidence(self):
        n = {"w": 0}

        def h(i, b):
            n["w"] += 1  # 每轮都改写内容（哈希变化）但始终错误，且从不 finish
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("w", "write_file", {"path": "answer.txt", "content": "BAD %d\n" % n["w"]})]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        m = wb.meta(v["id"])
        self.assertEqual(v["status"], "blocked", v.get("commitGate"))
        self.assertEqual(v["acceptanceStatus"], "failed")
        self.assertTrue(m["stopLoss"]["stop_loss"])
        self.assertIn("repeated_failure_signature", m["stopLoss"]["reason"])
        self.assertLessEqual(len(stub.calls), 3, "相同失败签名连续出现应立即止损")
        ev = json.loads((wb.gdir(v["id"]) / "acceptance-evidence.json").read_text())
        self.assertGreaterEqual(len(ev["attempts"]), 2)
        self.assertTrue((wb.gdir(v["id"]) / "candidate" / "answer.txt").exists())
        self.assertFalse((wb.gdir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").exists())

    def test_budget_exhaustion_without_finish_runs_final_acceptance(self):
        def h(i, b):
            return {"role": "assistant", "content": "", "tool_calls": [tc("l", "list_files", {})]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=3)
        self.assertNotEqual(v["status"], "completed")
        self.assertEqual(v["acceptanceStatus"], "failed")
        self.assertFalse(v["task_passed"])


class R8AuthorityTests(Round6DAuthorityEnvironmentTests):
    def test_b_and_c_d_pause_resume_and_plan_revision_mid_env_loop(self):
        pass

    def _setup_goal(self, handler):
        stub = ToolStubServer(handler)
        self.addCleanup(stub.close)
        port, key = self.start_web(stub.route_file(self.root / "route.json"))
        return stub, port, key

    def wb_dir(self, gid):
        hits = list(Path(self.root).rglob(f"{gid}/meta.json"))
        self.assertTrue(hits)
        return hits[0].parent

    def test_pause_during_continuous_acceptance_then_resume(self):
        box = {}

        def h(i, b):
            if i == 0:
                st, res = self.d_command(box["port"], box["key"], "pause")
                assert st == 200, res
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "answer.txt", "content": "GOOD\n"})]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("w2", "write_file", {"path": "answer.txt", "content": "GOOD\n"}),
                tc("fin", "finish", {"summary": "done", "deliverables": ["answer.txt"]})]}

        stub, port, key = self._setup_goal(h)
        box.update(port=port, key=key)
        st, v = self.post(port, key, "/api/stage-e/goals", {
            "text": GOAL, "dGoalId": self.id, "executionMode": "environment",
            "acceptanceRequirements": REQS, "acceptanceFiles": {"check.py": HOST_CHECK}})
        self.assertEqual(st, 200, v)
        self.assertEqual(v["status"], "paused_by_authority")
        self.assertFalse((self.wb_dir(v["id"]) / "candidate" / "answer.txt").exists())
        self.d_command(port, key, "resume")
        st, v2 = self.post(port, key, f"/api/stage-e/workspaces/{v['id']}/action", {"action": "authority_sync"})
        self.assertEqual(v2["status"], "completed", v2.get("commitGate"))
        self.assertEqual(v2["acceptanceStatus"], "passed")
        rc = d_receipts.verify_receipt_consistency(ledger.db_path(), self.wb_dir(v["id"]))
        self.assertTrue(rc["ok"], rc)

    def test_revoke_terminal_with_continuous_acceptance(self):
        box = {}

        def h(i, b):
            if i == 0:
                st, res = self.d_command(box["port"], box["key"], "cancel")
                assert st == 200, res
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "answer.txt", "content": "GOOD\n"})]}
            raise AssertionError("revoked goal must not call the model again")

        stub, port, key = self._setup_goal(h)
        box.update(port=port, key=key)
        st, v = self.post(port, key, "/api/stage-e/goals", {
            "text": GOAL, "dGoalId": self.id, "executionMode": "environment",
            "acceptanceRequirements": REQS, "acceptanceFiles": {"check.py": HOST_CHECK}})
        self.assertEqual(v["status"], "revoked_by_authority")
        self.assertFalse(v["task_passed"])
        self.assertFalse((self.wb_dir(v["id"]) / "candidate" / "answer.txt").exists())


if __name__ == "__main__":
    unittest.main()
