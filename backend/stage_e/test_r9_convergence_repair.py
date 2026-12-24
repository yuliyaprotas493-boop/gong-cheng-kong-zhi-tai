"""Stage E Round 9 · 有效收敛与有效纠错测试（本地协议桩，不调用真实模型）。

覆盖：通过后允许一次只读复核、第二次在同一已验证哈希上只读即收敛（最终版本复验 + D 提交授权）；
收敛前提交授权被 D 撤销时不得提交；通过后修改文件会重置收敛并重新验收；
失败后无改动轮提示一次、真实修改可恢复并通过；持续只读或重复相同调用则诚实提前止损并保留失败证据。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_r8_continuous_acceptance import GOAL, HOST_CHECK, REQS, R8ContinuousAcceptanceTests, joined  # noqa: E402
from test_round6_environment import Round6DAuthorityEnvironmentTests, ToolStubServer, tc  # noqa: E402
from stage_e import d_receipts, ledger  # noqa: E402

W_GOOD = tc("w", "write_file", {"path": "answer.txt", "content": "GOOD\n"})
W_BAD = tc("w", "write_file", {"path": "answer.txt", "content": "BAD\n"})


def rd(i):
    return tc("r%d" % i, "read_file", {"path": "answer.txt"})


class R9ConvergenceRepairTests(R8ContinuousAcceptanceTests):
    def test_post_pass_allows_one_review_then_converges(self):
        prompts = {}

        def h(i, b):
            prompts[i] = joined(b)
            if i == 0:
                return {"role": "assistant", "content": "", "tool_calls": [W_GOOD]}
            if i >= 3:
                raise AssertionError("redundant read-only loop after verified pass was not converged")
            return {"role": "assistant", "content": "", "tool_calls": [rd(i)]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        m = wb.meta(v["id"])
        self.assertEqual(len(stub.calls), 3, "通过轮 + 一次复核轮 + 第二次只读轮后收敛")
        self.assertIn("立即调用 finish", prompts[1])
        self.assertEqual(v["status"], "completed", v.get("commitGate"))
        self.assertTrue(m.get("converged_after_verified_pass"))
        self.assertEqual(m["convergence"]["finalRecheck"], "passed")
        self.assertEqual(m["acceptanceAttempts"][-1]["trigger"], "convergence_final_recheck")
        self.assertIn("commitAuthorization", m, "收敛仍必须经过 D/统一提交授权门")
        self.assertTrue(m["commitAuthorization"]["allowed"])
        self.assertEqual((wb.gdir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").read_text(), "GOOD\n")
        self.assertTrue(v["receiptConsistency"]["ok"])

    def test_model_finish_after_pass_is_not_marked_converged(self):
        def h(i, b):
            if i == 0:
                return {"role": "assistant", "content": "", "tool_calls": [W_GOOD]}
            return {"role": "assistant", "content": "", "tool_calls": [
                rd(i), tc("f", "finish", {"summary": "ok", "deliverables": ["answer.txt"]})]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        self.assertEqual(v["status"], "completed", v.get("commitGate"))
        self.assertFalse(wb.meta(v["id"]).get("converged_after_verified_pass"))

    def test_edit_after_pass_resets_convergence_and_reverifies(self):
        def h(i, b):
            if i == 0:
                return {"role": "assistant", "content": "", "tool_calls": [W_GOOD]}
            if i == 1:
                return {"role": "assistant", "content": "", "tool_calls": [rd(i)]}
            if i == 2:  # 复核后修改（改坏）→ 重置，重新验收为 failed
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("p", "write_file", {"path": "answer.txt", "content": "BAD\n"})]}
            if i == 3:  # 修复回 GOOD → 重新验收 passed
                return {"role": "assistant", "content": "", "tool_calls": [W_GOOD]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("f", "finish", {"summary": "ok", "deliverables": ["answer.txt"]})]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        m = wb.meta(v["id"])
        checks = [(c["step"], c["overallStatus"]) for c in m.get("continuousChecks") or []]
        self.assertEqual(checks, [(1, "passed"), (3, "failed"), (4, "passed")])
        self.assertEqual(v["status"], "completed", v.get("commitGate"))
        self.assertFalse(m.get("converged_after_verified_pass"))

    def test_failure_no_progress_nudges_once_then_real_edit_recovers(self):
        prompts = {}

        def h(i, b):
            prompts[i] = joined(b)
            if i == 0:
                return {"role": "assistant", "content": "", "tool_calls": [W_BAD]}
            if i == 1:
                return {"role": "assistant", "content": "", "tool_calls": [rd(i)]}
            if i == 2:
                return {"role": "assistant", "content": "", "tool_calls": [W_GOOD]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("f", "finish", {"summary": "ok", "deliverables": ["answer.txt"]})]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        self.assertNotIn("有效纠错提示", prompts[1])
        self.assertIn("有效纠错提示", prompts[2])
        self.assertIn("host-answer", prompts[2])
        self.assertEqual(v["status"], "completed", v.get("commitGate"))
        self.assertEqual(v["acceptanceStatus"], "passed")

    def test_failure_spinning_readonly_stops_early_with_evidence(self):
        def h(i, b):
            if i == 0:
                return {"role": "assistant", "content": "", "tool_calls": [W_BAD]}
            return {"role": "assistant", "content": "", "tool_calls": [tc("l%d" % i, "list_files", {"subdir": "."})]
                    if i % 2 else [rd(i)]}

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        m = wb.meta(v["id"])
        self.assertEqual(v["status"], "blocked", v.get("commitGate"))
        self.assertEqual(m["stopLoss"]["reason"], "no_progress_after_failure_feedback")
        self.assertEqual(m.get("stop_loss_reason"), "no_progress_after_failure_feedback")
        self.assertEqual(len(stub.calls), 3, "失败轮 + 两次无改动轮即止损，不烧完预算")
        self.assertEqual(v["acceptanceStatus"], "failed")
        self.assertTrue((wb.gdir(v["id"]) / "candidate" / "answer.txt").exists())
        self.assertFalse((wb.gdir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").exists())
        ev = json.loads((wb.gdir(v["id"]) / "acceptance-evidence.json").read_text())
        self.assertGreaterEqual(len(ev["attempts"]), 1)

    def test_failure_identical_call_repeated_three_times_stops(self):
        def h(i, b):
            if i == 0:
                return {"role": "assistant", "content": "", "tool_calls": [W_BAD, rd(0)]}
            if i == 1:  # 改写同样错误内容（哈希不变）并重复同一读取
                return {"role": "assistant", "content": "", "tool_calls": [W_BAD, rd(0)]}
            if i == 2:
                return {"role": "assistant", "content": "", "tool_calls": [rd(0)]}
            raise AssertionError("identical repeated calls were not stopped")

        stub, wb = self.start(h)
        v = self.submit(wb, max_steps=10)
        m = wb.meta(v["id"])
        self.assertEqual(v["status"], "blocked", v.get("commitGate"))
        self.assertEqual(m["stopLoss"]["reason"], "no_progress_after_failure_feedback")
        self.assertLess(len(stub.calls), 10)


class R9ConvergenceAuthorityTests(Round6DAuthorityEnvironmentTests):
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

    def test_revoke_before_convergence_blocks_commit(self):
        box = {}

        def h(i, b):
            if i == 0:
                return {"role": "assistant", "content": "", "tool_calls": [W_GOOD]}
            if i == 2:
                st, res = self.d_command(box["port"], box["key"], "cancel")
                assert st == 200, res
            return {"role": "assistant", "content": "", "tool_calls": [rd(i)]}

        stub, port, key = self._setup_goal(h)
        box.update(port=port, key=key)
        st, v = self.post(port, key, "/api/stage-e/goals", {
            "text": GOAL, "dGoalId": self.id, "executionMode": "environment",
            "acceptanceRequirements": REQS, "acceptanceFiles": {"check.py": HOST_CHECK}})
        self.assertEqual(st, 200, v)
        self.assertNotEqual(v["status"], "completed", v.get("commitGate"))
        self.assertFalse(v["task_passed"])
        self.assertFalse((self.wb_dir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").exists())

    def test_pause_before_convergence_blocks_commit_then_resume(self):
        box = {}

        def h(i, b):
            if i == 0:
                return {"role": "assistant", "content": "", "tool_calls": [W_GOOD]}
            if i == 2:
                st, res = self.d_command(box["port"], box["key"], "pause")
                assert st == 200, res
            return {"role": "assistant", "content": "", "tool_calls": [rd(i)]}

        stub, port, key = self._setup_goal(h)
        box.update(port=port, key=key)
        st, v = self.post(port, key, "/api/stage-e/goals", {
            "text": GOAL, "dGoalId": self.id, "executionMode": "environment",
            "acceptanceRequirements": REQS, "acceptanceFiles": {"check.py": HOST_CHECK}})
        self.assertEqual(v["status"], "paused_by_authority", v.get("commitGate"))
        self.assertFalse((self.wb_dir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").exists())
        self.d_command(port, key, "resume")
        st, v2 = self.post(port, key, f"/api/stage-e/workspaces/{v['id']}/action", {"action": "authority_sync"})
        self.assertEqual(v2["status"], "completed", v2.get("commitGate"))
        rc = d_receipts.verify_receipt_consistency(ledger.db_path(), self.wb_dir(v["id"]))
        self.assertTrue(rc["ok"], rc)


if __name__ == "__main__":
    unittest.main()
