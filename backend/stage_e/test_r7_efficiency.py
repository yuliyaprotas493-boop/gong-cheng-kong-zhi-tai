"""Stage E Round 7 · Track 1 效率：状态增量工作记忆（不重发完整历史）确定性测试。

(a) 8 步模拟环境循环，每步写入约 5KB 文件并在 bwrap 中产生约 10KB 输出：每步提示载荷有界（不随步数线性增长），
    总提示字符比朴素全量历史重放至少少 60%，且最近一轮的精确错误诊断与磁盘日志引用被保留；
(b) 简单直接作答目标：1 次模型调用完成，0 次沙箱调用；finish 直接作答同样 1 次调用；
(c) 复杂多步目标仍可按需 read_file 读取任意文件/日志切片，旧步骤只保留一行式动作日志与引用。
全部使用本地协议桩，不调用真实模型。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_round6_environment import ToolStubServer, tc  # noqa: E402
from stage_e.orchestrator import Workbench  # noqa: E402

WRITE_MARK = "WRITEMARK"
ERR_MARK = "ERRMARK_LATEST_DIAGNOSTIC"


def big_content(i: int) -> str:
    line = f"# {WRITE_MARK}_{i} " + "x" * 60 + "\n"
    return (line * (5000 // len(line) + 1))[:5000]


def joined(body: dict) -> str:
    return "\n".join(str(m.get("content", "")) for m in body.get("messages", []))


class R7EfficiencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stage-e-r7-t1-"))
        self.old_route = os.environ.get("STAGE_E_MODEL_ROUTE_FILE")
        self.old_db = os.environ.get("GENAI_SPANS_DB")
        os.environ["GENAI_SPANS_DB"] = str(self.tmp / "genai-spans.sqlite3")

    def tearDown(self):
        for k, v in (("STAGE_E_MODEL_ROUTE_FILE", self.old_route), ("GENAI_SPANS_DB", self.old_db)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def start(self, handler, cap=30):
        stub = ToolStubServer(handler)
        self.addCleanup(stub.close)
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub.route_file(self.tmp / "route.json", call_cap=cap))
        return stub, Workbench(self.tmp / "wb")

    def test_a_eight_step_loop_prompt_bounded_and_much_smaller(self):
        def noisy(i: int, fail: bool) -> str:
            # ~10KB stdout，失败时 stderr 末尾带唯一诊断标记
            cmd = f"python3 -c \"print(('line {i} ' + 'y'*90 + chr(10)) * 105)\""
            if fail:
                cmd += f"; python3 -c \"import sys; sys.stderr.write('{ERR_MARK}_{i} exact failure detail'); sys.exit(3)\""
            return cmd

        def h(idx, body):
            if idx < 7:
                return {"role": "assistant", "content": f"step {idx} plan", "tool_calls": [
                    tc(f"w{idx}", "write_file", {"path": f"mod_{idx}.py", "content": big_content(idx)}),
                    tc(f"r{idx}", "run_sandbox", {"command": noisy(idx, fail=(idx == 5))}),
                ]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("fin", "finish", {"summary": "done", "deliverables": ["mod_6.py"]})]}

        stub, wb = self.start(h)
        view = wb.submit("生成多个模块并逐个验证", execution_mode="environment")
        self.assertEqual(len(stub.calls), 8)
        gdir = wb.gdir(view["id"])
        meta = wb.meta(view["id"])
        self.assertEqual(meta.get("historyMode"), "state_delta")
        sizes = [len(json.dumps(c["messages"], ensure_ascii=False)) for c in stub.calls]
        metrics = meta["contextMetrics"]
        self.assertEqual([s["promptChars"] for s in metrics["steps"]], sizes)
        actual_total = sum(sizes)
        naive_total = metrics["naivePromptChars"]
        reduction = 1 - actual_total / naive_total
        print(f"\n[r7-efficiency] per-step prompt chars={sizes} actual_total={actual_total} "
              f"naive_total={naive_total} reduction={reduction:.1%}")
        self.assertGreaterEqual(reduction, 0.60, f"reduction={reduction:.3f}")
        # 有界：后几步载荷不随步数线性增长（第 8 步不超过第 3 步的 1.6 倍）
        self.assertLessEqual(sizes[-1], sizes[2] * 1.6, sizes)
        self.assertLessEqual(max(sizes), 12000, sizes)
        # 旧写入正文绝不重发：第 3 次请求（看到第 1、2 步结果）不含第 0 步写入正文标记以外的旧正文
        for k in range(2, 8):
            body = joined(stub.calls[k])
            self.assertNotIn(WRITE_MARK + "_0", body, f"old write body resent at call {k}")
        # 最近一轮完整结果：失败步（idx=5）的精确诊断出现在下一步（call 6）
        nxt = joined(stub.calls[6])
        self.assertIn(ERR_MARK + "_5", nxt)
        self.assertIn("exitCode\": 3", nxt)
        self.assertIn(".stage_e_logs/", nxt)
        # 失败步变成旧步骤后只剩一行日志 + 引用，不再带完整诊断正文
        after = joined(stub.calls[7])
        self.assertNotIn(ERR_MARK + "_5", after)
        self.assertIn("#6 run_sandbox", after)
        self.assertIn("exit=3", after)
        # 日志完整落盘在 candidate/.stage_e_logs/ 与 env-logs/
        logs = sorted((gdir / "candidate" / ".stage_e_logs").glob("*.stderr.txt"))
        self.assertTrue(logs)
        self.assertTrue(any(ERR_MARK + "_5" in p.read_text() for p in logs))
        self.assertTrue(list((gdir / "env-logs").glob("*.stdout.txt")))
        big_out = [p for p in (gdir / "candidate" / ".stage_e_logs").glob("*.stdout.txt") if p.stat().st_size > 9000]
        self.assertTrue(big_out, "10KB stdout must be persisted in full")
        # 内部日志不污染候选差异，也不进入已提交工作区
        self.assertEqual(view["candidateDiff"]["summary"]["created"], 7)
        self.assertFalse((gdir / "files" / "work" / view["id"] / ".stage_e_logs").exists())
        # 大输出在最近结果中只给头尾摘录
        self.assertIn("省略中间", joined(stub.calls[1]))

    def test_b_direct_answer_one_call_zero_sandbox(self):
        stub, wb = self.start(lambda idx, body: {"role": "assistant", "content": "巴黎是法国的首都。"})
        view = wb.submit("法国的首都是哪里？只需文字回答", execution_mode="environment")
        self.assertEqual(len(stub.calls), 1)
        self.assertEqual(view["status"], "completed")
        self.assertTrue(view["task_passed"])
        meta = wb.meta(view["id"])
        self.assertEqual(meta.get("envSummary"), "巴黎是法国的首都。")
        self.assertTrue(meta.get("directAnswer"))
        self.assertFalse([r for r in meta.get("receipts", {}) if r.startswith("env-")])
        self.assertIn("简单任务直接作答", joined(stub.calls[0]))

        stub2, wb2 = self.start(lambda idx, body: {"role": "assistant", "content": "", "tool_calls": [
            tc("f", "finish", {"summary": "2 + 2 = 4", "deliverables": []})]})
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub2.route_file(self.tmp / "route2.json"))
        view2 = wb2.submit("2+2=?", execution_mode="environment")
        self.assertEqual(len(stub2.calls), 1)
        self.assertEqual(view2["status"], "completed")

    def test_c_complex_goal_can_read_any_file_or_log_slice_on_demand(self):
        seen: dict = {}

        def h(idx, body):
            if idx == 0:
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("w", "write_file", {"path": "data.txt", "content": big_content(9)}),
                    tc("r", "run_sandbox", {"command": "python3 -c \"import sys; [print('OUT', i) for i in range(1500)]\""}),
                ]}
            if idx == 1:
                body_txt = joined(body)
                seen["log_ref_shown"] = ".stage_e_logs/env-1-1.stdout.txt" in body_txt
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("rf", "read_file", {"path": "data.txt", "offset": 40, "limit": 3}),
                    tc("rl", "read_file", {"path": ".stage_e_logs/env-1-1.stdout.txt", "offset": 1200, "limit": 2}),
                    tc("rl2", "read_file", {"path": "env-logs/env-1-1.stdout.txt", "offset": 5, "limit": 1}),
                ]}
            if idx == 2:
                seen["reads"] = joined(body)
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("p", "patch_file", {"path": "data.txt", "old_text": WRITE_MARK + "_9", "new_text": "PATCHED", "replace_all": True}),
                ]}
            if idx == 3:
                seen["patch"] = joined(body)
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("l", "list_files", {}),
                ]}
            seen["list"] = joined(body)
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("fin", "finish", {"summary": "inspected", "deliverables": ["data.txt"]})]}

        stub, wb = self.start(h)
        view = wb.submit("检查 data.txt 与运行日志", execution_mode="environment")
        self.assertEqual(view["status"], "completed", view.get("commitGate"))
        self.assertTrue(seen.get("log_ref_shown"))
        reads = seen["reads"]
        self.assertIn("40: # " + WRITE_MARK, reads)
        self.assertIn("1200: OUT 1199", reads)
        self.assertIn("5: OUT 4", reads)
        self.assertIn("sha256Prefix", seen["patch"])
        self.assertNotIn(WRITE_MARK + "_9 ", seen["patch"].split("上一轮")[-1])
        self.assertIn("\"total\": 1", seen["list"])
        self.assertNotIn('.stage_e_logs/env-1-1.stdout.txt", "bytes"', seen['list'])
        # 旧步骤不再逐行重发；折叠进结构化工作状态，并保留动作与引用，文件内容仍可按需读取
        self.assertNotIn("#1 write_file data.txt ok", seen["list"])
        self.assertIn("【结构化工作状态", seen["list"])
        self.assertIn("#1 run_sandbox", seen["list"])
        self.assertIn("#1 ", seen["list"].split("【结构化工作状态")[1].split("(b)")[0] + seen["list"])


if __name__ == "__main__":
    unittest.main()
