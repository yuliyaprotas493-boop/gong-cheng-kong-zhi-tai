"""Stage E Round 6 · 环境优先闭环（Environment-First Closed Loop）确定性集成测试。

覆盖五项硬验收：
(a) 单模型直接进环境求解 + bwrap 沙箱测试 + 确定性提交门 + 同表达 ui（0 额外 GenUI 调用）+ D 账本费用为 NULL；
(b) 经真实 goal_web /api/goal-control 在环境循环中途暂停，E 立即停在 paused_by_authority 且不产生后续动作，恢复后继续完成；
(c) D 侧 planRevision 1 -> 2 在环境循环中途生效并注入对话，模型按修订目标交付；
(d) 确定性提交门拦截失败候选（最后一次沙箱测试失败），已提交工作区不被污染，task_passed=False 且 integrity_passed=True；
(e) 跨进程冷接手（cold_handoff）零漂移且不重复重放已完成步骤。
"""
from __future__ import annotations

import http.client
import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ORCA = Path(__file__).resolve().parents[1] / "orca"
sys.path.insert(0, str(ORCA))

import channel_tasks  # noqa: E402
import test_mobile_goal as mobile_fixture  # noqa: E402
from stage_e import handoff  # noqa: E402
from stage_e.orchestrator import Workbench  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class ToolStubServer:
    """本地 OpenAI-compatible tool_calls 协议桩，按脚本化步骤返回工具调用并可选执行回调。"""

    def __init__(self, handler):
        self.handler = handler
        self.calls: list[dict] = []
        parent = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                idx = len(parent.calls)
                parent.calls.append(body)
                msg = parent.handler(idx, body)
                resp = {
                    "id": f"stub-{idx}",
                    "model": "stub-env-model",
                    "choices": [{"index": 0, "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop",
                                 "message": msg}],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165},
                }
                raw = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()

    def route_file(self, path: Path, *, funding: str = "user_authorized_test", call_cap: int = 20) -> Path:
        cfg = {"sources": [{
            "id": "stub-env",
            "adapter": "openai-compatible",
            "baseUrl": f"http://127.0.0.1:{self.port}/v1",
            "model": "stub-env-model",
            "funding": funding,
            "allowLoopback": True,
            "protocolTestHarness": True,
            "maxTokens": 4096,
            "callCap": call_cap,
            "callLedger": str(path.parent / "call-ledger.json"),
        }]}
        path.write_text(json.dumps(cfg), encoding="utf-8")
        return path

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def tc(call_id: str, name: str, args: dict) -> dict:
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


class Round6EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stage-e-r6-"))
        self.old_route = os.environ.get("STAGE_E_MODEL_ROUTE_FILE")
        self.old_db = os.environ.get("GENAI_SPANS_DB")
        os.environ["GENAI_SPANS_DB"] = str(self.tmp / "genai-spans.sqlite3")

    def tearDown(self):
        if self.old_route is None:
            os.environ.pop("STAGE_E_MODEL_ROUTE_FILE", None)
        else:
            os.environ["STAGE_E_MODEL_ROUTE_FILE"] = self.old_route
        if self.old_db is None:
            os.environ.pop("GENAI_SPANS_DB", None)
        else:
            os.environ["GENAI_SPANS_DB"] = self.old_db

    def test_a_direct_solve_commit_gate_and_zero_extra_genui(self):
        def h(idx, body):
            if idx == 0:
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("c1", "write_file", {"path": "calc.py", "content": "def add(a, b): return a + b\nprint(add(2, 3))\n"}),
                    tc("c2", "run_sandbox", {"command": "python3 calc.py"}),
                ]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("c3", "finish", {
                    "summary": "已创建 calc.py 并在 bwrap 沙箱验证输出 5。",
                    "deliverables": ["calc.py"],
                    "ui": {
                        "protocol": "stage-e.genui/1",
                        "basedOn": 1,
                        "origin": "model",
                        "root": {"id": "root", "type": "Stack", "props": {"gap": 2}, "children": [
                            {"id": "h1", "type": "Heading", "props": {"text": {"$fact": "text"}, "level": 1}},
                            {"id": "s1", "type": "Status", "props": {"text": {"$fact": "statusLabel"}}},
                        ]},
                    },
                }),
            ]}

        stub = ToolStubServer(h)
        self.addCleanup(stub.close)
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub.route_file(self.tmp / "route.json"))
        wb = Workbench(self.tmp / "wb")
        view = wb.submit("写一个 calc.py 计算 2+3 并验证", execution_mode="environment")

        self.assertEqual(view["executionMode"], "environment")
        self.assertEqual(view["status"], "completed")
        self.assertTrue(view["task_passed"])
        self.assertTrue(view["integrity_passed"])
        self.assertGreaterEqual(view["stateVersion"], 3)
        self.assertEqual(view["candidateDiff"]["summary"]["created"], 1)
        self.assertEqual(len(stub.calls), 2)  # 0 extra GenUI model calls!
        self.assertEqual(view["provenance"]["declaration"]["source"], "same_work_semantics")
        self.assertEqual(view["provenance"]["declaration"]["extraModelCalls"], 0)
        self.assertFalse(view["cost"]["known"])
        committed = wb.gdir(view["id"]) / "files" / "work" / view["id"] / "calc.py"
        self.assertTrue(committed.is_file())

        # Verify cold_handoff (e): zero drift, zero duplicate replay
        ho = handoff.cold_handoff(wb, view["id"])
        self.assertEqual(ho["handoff"]["drift"], [])
        self.assertEqual(ho["handoff"]["rerunCompletedUnits"], [])
        self.assertEqual(len(stub.calls), 2)

        # Independent verify passes both task & integrity
        ver = handoff.independent_verify(wb, view["id"])
        self.assertTrue(ver["task_passed"])
        self.assertTrue(ver["integrity_passed"])

    def test_d_blocked_candidate_does_not_overwrite_committed_state(self):
        def h(idx, body):
            if idx == 0:
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("c1", "write_file", {"path": "app.py", "content": "BROKEN_CONTENT\n"}),
                    tc("c2", "run_sandbox", {"command": "python3 -c 'import sys; sys.exit(2)'"}),
                ]}
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("c3", "finish", {"summary": "尝试完成但测试失败", "deliverables": ["app.py"]}),
            ]}

        stub = ToolStubServer(h)
        self.addCleanup(stub.close)
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub.route_file(self.tmp / "route.json"))
        wb = Workbench(self.tmp / "wb")
        view = wb.submit("修改 app.py 并通过测试", execution_mode="environment",
                         seed_files={"app.py": "ORIGINAL_GOOD_CONTENT\n"})

        self.assertEqual(view["status"], "blocked")
        self.assertFalse(view["task_passed"])
        self.assertTrue(view["integrity_passed"])
        self.assertFalse(view["commitGate"]["passed"])
        self.assertTrue(any("last_sandbox_failed" in r for r in view["commitGate"]["reasons"]))
        # Committed workspace must still hold ORIGINAL_GOOD_CONTENT (never overwritten by failed candidate!)
        committed = wb.gdir(view["id"]) / "files" / "work" / view["id"] / "app.py"
        self.assertEqual(committed.read_text("utf-8"), "ORIGINAL_GOOD_CONTENT\n")
        # Candidate holds the unpromoted broken content
        cand = wb.gdir(view["id"]) / "candidate" / "app.py"
        self.assertEqual(cand.read_text("utf-8"), "BROKEN_CONTENT\n")


class Round6DAuthorityEnvironmentTests(unittest.TestCase):
    setUp = mobile_fixture.MobileTests.setUp

    def start_web(self, route_file: Path):
        port = free_port()
        env = dict(os.environ)
        env["STAGE_E_MODEL_ROUTE_FILE"] = str(route_file)
        proc = subprocess.Popen([sys.executable, str(ORCA / "goal_web.py"), str(self.file), "--port", str(port)],
                                cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
        self.addCleanup(lambda: (proc.terminate(), proc.wait(timeout=10)))
        import urllib.request
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1).read()
                break
            except Exception:
                if proc.poll() is not None:
                    raise RuntimeError("goal_web exited")
                time.sleep(0.1)
        return port, (self.root / ".goal-web-key").read_text().strip()

    def post(self, port, key, path, body, owner=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key,
                   "Origin": f"http://127.0.0.1:{port}"}
        if owner:
            headers["X-Owner-Session"] = owner
        conn.request("POST", path, json.dumps(body), headers)
        r = conn.getresponse()
        data = json.loads(r.read())
        conn.close()
        return r.status, data

    def d_command(self, port, key, cmd):
        st, lst = self.post(port, key, "/api/goal-control", {"action": "list"})
        self.assertEqual(st, 200, lst)
        owner = lst["ownerSession"]
        st, detail = self.post(port, key, "/api/goal-control", {"id": self.id, "action": "detail"}, owner)
        self.assertEqual(st, 200, detail)
        return self.post(port, key, "/api/goal-control",
                         {"id": self.id, "action": "command", "command": f"{cmd} {detail['status']['revision']}"}, owner)

    def test_b_and_c_d_pause_resume_and_plan_revision_mid_env_loop(self):
        port_box: dict = {}

        def h(idx, body):
            if idx == 0:
                # Mid-loop: pause D goal via real /api/goal-control BEFORE step 2 runs!
                st, res = self.d_command(port_box["port"], port_box["key"], "pause")
                assert st == 200 and res.get("phase") == "paused", res
                return {"role": "assistant", "content": "", "tool_calls": [
                    tc("c1", "write_file", {"path": "out.txt", "content": "v1_draft\n"}),
                ]}
            # Step 2 (after D resume + planRevision=2): verify revision injected into messages!
            joined = "\n".join(str(m.get("content", "")) for m in body.get("messages", []))
            assert "planRevision=2" in joined, f"Expected planRevision=2 in messages: {joined[-400:]}"
            return {"role": "assistant", "content": "", "tool_calls": [
                tc("c2", "write_file", {"path": "out.txt", "content": "v2_revised_final\n"}),
                tc("c3", "finish", {"summary": "按 D 权威修订版 2 完成交付", "deliverables": ["out.txt"]}),
            ]}

        stub = ToolStubServer(h)
        self.addCleanup(stub.close)
        rfile = stub.route_file(self.root / "route.json")
        port, key = self.start_web(rfile)
        port_box["port"], port_box["key"] = port, key

        # Submit environment goal bound to D goal
        st, view = self.post(port, key, "/api/stage-e/goals",
                             {"text": "生成 out.txt", "dGoalId": self.id, "executionMode": "environment"})
        self.assertEqual(st, 200, view)
        # Because D was paused during step 1, step 1's write_file is blocked by authority gate BEFORE writing!
        self.assertEqual(view["status"], "paused_by_authority")
        self.assertFalse(view["task_passed"])
        self.assertEqual(len(stub.calls), 1)
        gid = view["id"]

        # Resume D goal via real /api/goal-control, then revise D planRevision 1 -> 2
        st, res = self.d_command(port, key, "resume")
        self.assertEqual(st, 200, res)
        store = channel_tasks.ChannelTasks(self.db)
        root = store.get_task(self.id)
        steps = [dict(s) for s in root["goalContract"]["contract"]["steps"]]
        steps[0]["instruction"] = "输出修订版 v2_revised_final"
        import goal_planner
        snap = goal_planner.gc.plan_snapshot(store, root)
        store.revise_goal_plan(self.id, steps=steps, expected_snapshot=snap, evidence="用户改口要求输出 v2_revised_final")

        # Trigger E authority_sync -> resumes environment loop, observes planRevision=2, finishes & commits
        st, view2 = self.post(port, key, f"/api/stage-e/workspaces/{gid}/action", {"action": "authority_sync"})
        self.assertEqual(st, 200, view2)
        self.assertEqual(view2["status"], "completed")
        self.assertTrue(view2["task_passed"])
        self.assertTrue(view2["integrity_passed"])
        self.assertEqual(len(stub.calls), 2)
        revs = (view2.get("authority") or {}).get("revisions") or []
        self.assertTrue(any(r.get("planRevision") == 2 for r in revs))


if __name__ == "__main__":
    unittest.main()
