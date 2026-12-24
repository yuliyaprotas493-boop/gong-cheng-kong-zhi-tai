"""Stage E Closure (Round 7) · 三路统一集成测试（本地协议桩，不调用真实模型）。

证明效率（状态增量上下文 + 直接作答）、真实验收（目标绑定三态提交门、宿主检查不被模型自贴 covers 绕过、
有界修复与止损、unknown 不完成）与统一底座（D 暂停 / 撤销 / 改口约束 E、统一 invocationId 回执一致）
在同一个 env_loop 中协同工作。
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ORCA = Path(__file__).resolve().parents[1] / "orca"
sys.path.insert(0, str(ORCA))

import channel_tasks  # noqa: E402
from test_round6_environment import Round6DAuthorityEnvironmentTests, ToolStubServer, tc  # noqa: E402
from stage_e import d_authority, d_receipts, ledger  # noqa: E402
from stage_e.orchestrator import Workbench  # noqa: E402

HOST_CHECK = "import pathlib,sys\nsys.exit(0 if pathlib.Path('answer.txt').read_text().strip() == 'GOOD' else 1)\n"
REQS = [{"id": "host-answer", "kind": "command_exit_zero", "command": "python3 .stage_e_host_checks/check.py",
         "covers": ["behavior:1"]}]


def joined(body: dict) -> str:
    return "\n".join(str(m.get("content", "")) for m in body.get("messages", []))


class R7ClosureIntegrationTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="stage-e-r7-closure-"))
        self.old_route = os.environ.get("STAGE_E_MODEL_ROUTE_FILE")
        self.old_db = os.environ.get("GENAI_SPANS_DB")
        os.environ["GENAI_SPANS_DB"] = str(self.tmp / "genai-spans.sqlite3")

    def tearDown(self):
        for k, v in (("STAGE_E_MODEL_ROUTE_FILE", self.old_route), ("GENAI_SPANS_DB", self.old_db)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def start(self, handler):
        stub = ToolStubServer(handler)
        self.addCleanup(stub.close)
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub.route_file(self.tmp / "route.json"))
        return stub, Workbench(self.tmp / ("wb-%d" % len(stub.calls) + str(id(stub))))

    def receipts(self, wb, gid):
        return d_authority.read_jsonl(wb.gdir(gid) / d_receipts.RECEIPTS)

    def test_direct_answer_state_delta_and_receipts(self):
        stub, wb = self.start(lambda i, b: {"role": "assistant", "content": "巴黎是法国的首都。"})
        v = wb.submit("法国的首都是哪里？只需文字回答", execution_mode="environment")
        self.assertEqual(v["status"], "completed", v.get("commitGate"))
        self.assertEqual(v["acceptanceStatus"], "passed")
        self.assertTrue(v["task_passed"])
        self.assertEqual(len(stub.calls), 1)
        self.assertEqual(v["historyMode"], "state_delta")
        self.assertEqual(v["invocationReceiptCount"], 1)
        self.assertTrue(v["receiptConsistency"]["ok"], v["receiptConsistency"])
        self.assertIn("真实验收通过", v["acceptanceLabel"])
        rec = self.receipts(wb, v["id"])
        self.assertEqual(rec[0]["invocationId"], wb.meta(v["id"])["modelCalls"][0]["invocationId"])
        self.assertIsNone(rec[0]["costUsd"])

    def test_failed_acceptance_bounded_repair_then_commit_and_host_check_not_bypassed(self):
        seen = {}

        def h(i, b):
            if i == 0:  # 错误答案 + 模型自写"通过"脚本并自贴 covers 标签，企图冒充验收
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "answer.txt", "content": "BAD\n"}),
                    tc("f", "write_file", {"path": "fake_check.py", "content": "print('python3 check')\n"}),
                    tc("r", "run_sandbox", {"command": "python3 fake_check.py", "covers": ["host-answer"]}),
                    tc("fin", "finish", {"summary": "完成", "deliverables": ["answer.txt"]}),
                ]}
            seen["repair_prompt"] = joined(b)
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("p", "write_file", {"path": "answer.txt", "content": "GOOD\n"}),
                tc("fin2", "finish", {"summary": "已修复", "deliverables": ["answer.txt"]}),
            ]}

        stub, wb = self.start(h)
        v = wb.submit("写出 answer.txt，内容必须为 GOOD", execution_mode="environment",
                      acceptance_requirements=REQS, acceptance_files={"check.py": HOST_CHECK})
        self.assertEqual(v["status"], "completed", v.get("commitGate"))
        self.assertEqual(v["acceptanceStatus"], "passed")
        self.assertEqual(len(stub.calls), 2)
        self.assertIn("真实验收未通过", seen["repair_prompt"])
        self.assertIn("host-answer", seen["repair_prompt"])
        m = wb.meta(v["id"])
        self.assertEqual([a["overallStatus"] for a in m["acceptanceAttempts"]], ["failed", "passed"])
        self.assertTrue(all(r.get("sandbox") for r in m["acceptanceHostRuns"]))
        self.assertEqual((wb.gdir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").read_text(), "GOOD\n")
        self.assertFalse((wb.gdir(v["id"]) / "files" / "work" / v["id"] / ".stage_e_host_checks").exists())
        self.assertFalse((wb.gdir(v["id"]) / "candidate" / ".stage_e_host_checks").exists())
        self.assertTrue(v["receiptConsistency"]["ok"])

    def test_model_covers_cannot_pass_failing_host_check_stop_loss(self):
        def h(i, b):
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("w", "write_file", {"path": "answer.txt", "content": "BAD\n"}),
                tc("r", "run_sandbox", {"command": "python3 -c \"print('check ok')\""}),
                tc("fin", "finish", {"summary": "全部通过", "deliverables": ["answer.txt"]}),
            ]}

        stub, wb = self.start(h)
        v = wb.submit("写出 answer.txt，内容必须为 GOOD", execution_mode="environment", max_steps=8,
                      acceptance_requirements=REQS, acceptance_files={"check.py": HOST_CHECK})
        self.assertEqual(v["status"], "blocked", v.get("commitGate"))
        self.assertEqual(v["acceptanceStatus"], "failed")
        self.assertFalse(v["task_passed"])
        self.assertTrue(v["integrity_passed"])
        m = wb.meta(v["id"])
        self.assertTrue(m["stopLoss"]["stop_loss"])
        self.assertIn("repeated_failure_signature", m["stopLoss"]["reason"])
        self.assertLessEqual(len(stub.calls), 3)
        self.assertFalse((wb.gdir(v["id"]) / "files" / "work" / v["id"] / "answer.txt").exists())
        ev = json.loads((wb.gdir(v["id"]) / "acceptance-evidence.json").read_text())
        self.assertGreaterEqual(len(ev["attempts"]), 2)

    def test_unknown_acceptance_never_completed(self):
        def h(i, b):
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("w", "write_file", {"path": "chain_tool.py", "content": "def main():\n    return 0\n"}),
                tc("fin", "finish", {"summary": "done", "deliverables": ["chain_tool.py"]}),
            ]}

        stub, wb = self.start(h)
        goal = ("编写 chain_tool.py。命令：python3 chain_tool.py verify <file.jsonl>。"
                "出错行及其后受影响的行都应报告。最终交付文件名必须是 chain_tool.py。")
        v = wb.submit(goal, execution_mode="environment")
        self.assertNotEqual(v["status"], "completed")
        self.assertEqual(v["acceptanceStatus"], "unknown")
        self.assertEqual(v["status"], "needs_reconcile", v.get("commitGate"))
        self.assertFalse(v["task_passed"])
        self.assertEqual(len(stub.calls), 1)


class R7ClosureDAuthorityTests(Round6DAuthorityEnvironmentTests):
    def test_b_and_c_d_pause_resume_and_plan_revision_mid_env_loop(self):  # 继承用例不在本类重复统计
        pass

    def _setup_goal(self, handler):
        stub = ToolStubServer(handler)
        self.addCleanup(stub.close)
        port, key = self.start_web(stub.route_file(self.root / "route.json"))
        return stub, port, key

    def test_revoke_is_terminal_and_blocks_commit(self):
        box = {}

        def h(i, b):
            if i == 0:
                st, res = self.d_command(box["port"], box["key"], "cancel")
                assert st == 200, res
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "out.txt", "content": "should_not_exist\n"})]}
            raise AssertionError("revoked goal must not call the model again")

        stub, port, key = self._setup_goal(h)
        box.update(port=port, key=key)
        st, v = self.post(port, key, "/api/stage-e/goals",
                          {"text": "生成 out.txt", "dGoalId": self.id, "executionMode": "environment"})
        self.assertEqual(st, 200, v)
        self.assertEqual(v["status"], "revoked_by_authority")
        self.assertEqual(v["authorityStatus"], "revoked_by_authority")
        self.assertFalse(v["task_passed"])
        gid = v["id"]
        from stage_e.orchestrator import Workbench as WB
        self.assertFalse((self.wb_dir(gid) / "candidate" / "out.txt").exists())
        st, v2 = self.post(port, key, f"/api/stage-e/workspaces/{gid}/action", {"action": "authority_sync"})
        self.assertEqual(v2["status"], "revoked_by_authority")
        self.assertEqual(len(stub.calls), 1)
        rc = d_receipts.verify_receipt_consistency(ledger.db_path(), self.wb_dir(gid))
        self.assertTrue(rc["ok"], rc)

    def wb_dir(self, gid):
        hits = list(Path(self.root).rglob(f"{gid}/meta.json"))
        self.assertTrue(hits, "goal dir not found")
        return hits[0].parent

    def test_pause_blocks_and_resume_completes_with_consistent_receipts(self):
        box = {}

        def h(i, b):
            if i == 0:
                st, res = self.d_command(box["port"], box["key"], "pause")
                assert st == 200 and res.get("phase") == "paused", res
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "out.txt", "content": "v1\n"})]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("w2", "write_file", {"path": "out.txt", "content": "v1\n"}),
                tc("fin", "finish", {"summary": "done", "deliverables": ["out.txt"]})]}

        stub, port, key = self._setup_goal(h)
        box.update(port=port, key=key)
        st, v = self.post(port, key, "/api/stage-e/goals",
                          {"text": "生成 out.txt", "dGoalId": self.id, "executionMode": "environment"})
        self.assertEqual(v["status"], "paused_by_authority")
        self.assertFalse((self.wb_dir(v["id"]) / "candidate" / "out.txt").exists())
        self.d_command(port, key, "resume")
        st, v2 = self.post(port, key, f"/api/stage-e/workspaces/{v['id']}/action", {"action": "authority_sync"})
        self.assertEqual(v2["status"], "completed", v2.get("commitGate"))
        self.assertEqual(v2["acceptanceStatus"], "passed")
        self.assertEqual(v2["authorityStatus"] in ("active", "revised"), True)
        rc = d_receipts.verify_receipt_consistency(ledger.db_path(), self.wb_dir(v["id"]))
        self.assertTrue(rc["ok"], rc)
        self.assertEqual(rc["checked"], 2)
        recs = d_authority.read_jsonl(self.wb_dir(v["id"]) / d_receipts.RECEIPTS)
        self.assertTrue(all(r["dGoalId"] == self.id for r in recs))
        self.assertTrue(all(r["costUsd"] is None for r in recs))
        audit = d_authority.read_jsonl(self.wb_dir(v["id"]) / "d-authority-audit.jsonl")
        self.assertTrue(any(a["decision"] == "denied" and a["action"] == "file_write" for a in audit))
        self.assertTrue(any(a["action"] == "candidate_commit" and a["decision"] == "allowed" for a in audit))


if __name__ == "__main__":
    unittest.main()
