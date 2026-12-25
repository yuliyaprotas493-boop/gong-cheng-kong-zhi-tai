"""Zero-LLM formal HTTP closed loop against a local mock OpenAI-compatible server."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CANARY = "CANARY-FORMAL-SECRET-9f3a-do-not-persist"


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Mock:
    def __init__(self, commands, delay=0.0):
        self.commands = list(commands)
        self.delay = delay
        self.hits = 0
        self.port = free_port()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                outer.hits += 1
                if outer.delay:
                    time.sleep(outer.delay)
                cmd = outer.commands.pop(0) if outer.commands else "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"
                body = {
                    "id": "chatcmpl-mock",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "mock",
                    "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                        "role": "assistant", "content": "mock",
                        "tool_calls": [{"id": "call_%d" % outer.hits, "type": "function",
                                         "function": {"name": "bash", "arguments": json.dumps({"command": cmd})}}],
                    }}],
                    "usage": {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50},
                }
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d/v1" % self.port

    def close(self):
        self.httpd.shutdown()


class FormalExecutor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        data = root / "data"
        data.mkdir()
        cfg = root / "goals.json"
        cfg.write_text(json.dumps(dict(version=1, db=str(root / "db.sqlite"), dataDir=str(data), goals=[])))
        cls.port = free_port()
        env = {k: v for k, v in os.environ.items() if k != "STAGE_E_TEST_API_KEY"}
        env.pop("STAGE_E_MODEL_ROUTE_FILE", None)
        env["CANARY_UNUSED"] = CANARY
        cls.proc = subprocess.Popen([sys.executable, str(REPO / "backend/orca/goal_web.py"), str(cfg), "--port", str(cls.port)],
                                    cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        cls.base = "http://127.0.0.1:%d" % cls.port
        for _ in range(150):
            try:
                urllib.request.urlopen(cls.base + "/api/stage-e/health", timeout=1).read()
                break
            except Exception:
                if cls.proc.poll() is not None:
                    raise RuntimeError(cls.proc.stdout.read())
                time.sleep(0.1)
        cls.key = (data / ".goal-web-key").read_text().strip()
        cls.data = data

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)
        cls.tmp.cleanup()

    def call(self, method, path, body=None, auth=True):
        data = None if body is None else json.dumps(body).encode()
        headers = {"Content-Type": "application/json", "Origin": self.base}
        if auth:
            headers["Authorization"] = "Bearer " + self.key
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"raw": raw.decode()}

    def source(self):
        src = Path(tempfile.mkdtemp(dir=self.tmp.name))
        (src / "hello.txt").write_text("before\n")
        return src

    def wait(self, rid, wanted, timeout=90):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            code, last = self.call("GET", "/api/stage-e/executor/runs/" + rid)
            if code == 200 and last.get("status") in wanted:
                return last
            time.sleep(0.3)
        raise AssertionError(last)

    def test_unauthenticated_submit_is_403(self):
        code, _ = self.call("POST", "/api/stage-e/executor/runs", {"text": "x"}, auth=False)
        self.assertEqual(code, 403)

    def test_closed_loop_pass(self):
        mock = Mock([
            "printf 'after\\n' > hello.txt",
            "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT",
        ])
        src = self.source()
        before = (src / "hello.txt").read_text()
        try:
            code, body = self.call("POST", "/api/stage-e/executor/runs", {
                "text": "change hello.txt to after",
                "sourceDir": str(src),
                "apiBase": mock.base,
                "maxTokens": 20000,
                "maxSteps": 6,
                "checks": [{"id": "edit", "command": "grep -qx after hello.txt"}],
            })
            self.assertEqual(code, 202, body)
            rid = body["runId"]
            view = self.wait(rid, {"completed", "rejected", "interrupted"})
            self.assertEqual(view["status"], "completed", view)
            self.assertTrue(view["deliverable"]["present"], view)
            self.assertEqual(view["costBasis"], "unknown_model_cost")
            self.assertIsNone(view["cost"]["spentMicros"])
            self.assertTrue(view["receipts"], view)
            code, art = self.call("GET", f"/api/stage-e/executor/runs/{rid}/artifact?path=report.md")
            self.assertEqual(code, 200, art)
            self.assertIn("after", art["content"])
            self.assertEqual((src / "hello.txt").read_text(), before)
            code, _ = self.call("GET", f"/api/stage-e/executor/runs/{rid}/artifact?path=../spec.json")
            self.assertEqual(code, 400)
        finally:
            mock.close()

    def test_sigkill_resume_without_replay(self):
        mock = Mock([
            "printf 'after\\n' > hello.txt",
            "sleep 30",
            "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT",
        ], delay=0)
        src = self.source()
        try:
            code, body = self.call("POST", "/api/stage-e/executor/runs", {
                "text": "change hello.txt",
                "sourceDir": str(src),
                "apiBase": mock.base,
                "maxTokens": 20000,
                "maxSteps": 8,
                "checks": [{"id": "edit", "command": "grep -qx after hello.txt"}],
            })
            self.assertEqual(code, 202, body)
            rid = body["runId"]
            deadline = time.time() + 40
            pid = None
            while time.time() < deadline:
                _, view = self.call("GET", "/api/stage-e/executor/runs/" + rid)
                pid = view.get("pid")
                cand = self.data / "stage-e" / "executor" / rid / "candidate" / "hello.txt"
                if pid and cand.is_file() and cand.read_text().strip() == "after" and mock.hits >= 2:
                    break
                time.sleep(0.2)
            self.assertTrue(pid)
            os.kill(pid, signal.SIGKILL)
            view = self.wait(rid, {"interrupted"}, timeout=20)
            self.assertEqual(view["status"], "interrupted", view)
            actions_before = (view.get("usage") or {}).get("sandboxActions")
            mock.commands = ["echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"]
            mock.delay = 0
            code, resumed = self.call("POST", f"/api/stage-e/executor/runs/{rid}/resume", {})
            self.assertIn(code, (200, 202), resumed)
            done = self.wait(rid, {"completed", "rejected", "interrupted"})
            self.assertEqual(done["status"], "completed", done)
            cand = self.data / "stage-e" / "executor" / rid / "candidate" / "hello.txt"
            self.assertEqual(cand.read_text().strip(), "after")
            self.assertEqual((src / "hello.txt").read_text(), "before\n")
        finally:
            mock.close()

    def test_remote_api_base_rejected(self):
        src = self.source()
        code, body = self.call("POST", "/api/stage-e/executor/runs", {
            "text": "x", "sourceDir": str(src), "apiBase": "https://api.openai-next.com/v1",
            "checks": [{"id": "c", "command": "true"}],
        })
        self.assertEqual(code, 400, body)

    def test_step_cap_and_canary_and_workspace_boundary(self):
        mock = Mock(["printf 'after\\n' > hello.txt", "printf x > hello.txt", "printf y > hello.txt"])
        src = self.source()
        try:
            code, body = self.call("POST", "/api/stage-e/executor/runs", {
                "text": "edit", "sourceDir": str(src), "apiBase": mock.base,
                "maxTokens": 20000, "maxSteps": 1,
                "checks": [{"id": "edit", "command": "grep -qx after hello.txt"}],
            })
            self.assertEqual(code, 202, body)
            rid = body["runId"]
            view = self.wait(rid, {"completed", "rejected", "interrupted"})
            self.assertLessEqual(view["modelCalls"], 1, view)
            self.assertNotEqual(view["status"], "completed", view)
            run = self.data / "stage-e" / "executor" / rid
            blob = b""
            for f in run.rglob("*"):
                if f.is_file():
                    blob += f.read_bytes()
            self.assertNotIn(CANARY.encode(), blob)
            self.assertEqual((src / "hello.txt").read_text(), "before\n")
        finally:
            mock.close()

        mock = Mock([
            "touch /tmp/escape-probe || true; printf 'after\\n' > hello.txt",
            "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT",
        ])
        src = self.source()
        try:
            code, body = self.call("POST", "/api/stage-e/executor/runs", {
                "text": "edit", "sourceDir": str(src), "apiBase": mock.base,
                "maxTokens": 20000, "maxSteps": 6,
                "checks": [{"id": "edit", "command": "grep -qx after hello.txt"}],
            })
            rid = body["runId"]
            view = self.wait(rid, {"completed", "rejected", "interrupted"})
            self.assertIn(view["status"], {"completed", "rejected", "interrupted"})
            self.assertEqual((src / "hello.txt").read_text(), "before\n")
        finally:
            mock.close()
