import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import model_resources as mr
from test_model_resources import binding, policy


class ExternalAgent(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.calls = []
        self.mode = "ok"
        case = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.calls.append((self.path, self.headers.get("Authorization"), data))
                self.send_response(302 if case.mode == "redirect" else 200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Location", "/redirected")
                self.end_headers()
                ids = {key: data[key] for key in ("threadId", "runId")}
                frames = [dict(type="RUN_STARTED", **ids),
                          dict(type="TEXT_MESSAGE_START", messageId="m", role="assistant"),
                          dict(type="TEXT_MESSAGE_CONTENT", messageId="m", delta="已"),
                          dict(type="TEXT_MESSAGE_CONTENT", messageId="m", delta="接入"),
                          dict(type="TEXT_MESSAGE_END", messageId="m"),
                          dict(type="RUN_FINISHED", **ids)]
                if case.mode == "chunk":
                    frames[1:-1] = [dict(type="TEXT_MESSAGE_CHUNK", messageId="x", delta="已"),
                                    dict(type="TEXT_MESSAGE_CHUNK", delta="接入")]
                if case.mode == "interrupt":
                    frames[-1]["outcome"] = {"type":"interrupt", "interrupts":[{"id":"x"}]}
                if case.mode == "wrong":
                    frames[-1]["runId"] = "wrong"
                if case.mode == "tool":
                    frames.insert(-1, dict(type="TOOL_CALL_START"))
                if case.mode == "truncated":
                    frames.pop()
                raw = ": heartbeat\r\n\r\n" + "".join("data: " + json.dumps(f, ensure_ascii=False) + "\r\n\r\n" for f in frames)
                self.wfile.write(raw.encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval":0.02}, daemon=True).start()
        self.file = self.root / "routes.json"
        self.file.write_text(json.dumps({"agent":{"url":f"http://127.0.0.1:{server.server_port}/run",
                                                  "token":"fixture", "model":"writer", "funding":"free"}}))
        self.file.chmod(0o600)
        env = patch.dict(os.environ, CONSOLE_AG_UI_ROUTES_FILE=str(self.file))
        env.start()
        self.addCleanup(env.stop)
        self.raw = policy("agent", "ag-ui", "pool", "writer", order=["default"])
        self.index = mr.source_index({"version":1, "sources":[self.raw]})
        self.route = binding("agent", "ag-ui", "writer", "default", "default")

    def invoke(self, **kw):
        return mr.run_bound(self.root, self.index, [self.route], "id-" + self.mode, "问题",
                            seat="bing.1", action="research", **kw)

    def test_wire_and_replay(self):
        self.assertEqual(mr.discover(self.index)["sources"][0]["status"], "endpoint_configured")
        self.assertFalse(self.calls)
        for self.mode in ["ok", "chunk"]:
            rec = self.invoke()
            self.assertEqual(rec["state"], "completed", rec)
            self.assertEqual(rec["output"], "已接入")
            self.assertEqual(rec, self.invoke())
            path, auth, payload = self.calls[-1]
            self.assertEqual((path, auth), ("/run", "Bearer fixture"))
            self.assertEqual(payload["tools"], [])
            self.assertEqual(payload["messages"][0]["content"], "问题")
            self.assertEqual(payload["runId"], rec["attempts"][0]["runId"])
            self.assertFalse(rec["attempts"][0]["modelVerified"])
            self.assertNotIn("fixture", json.dumps(rec))
        self.assertEqual(len(self.calls), 2)

    def test_reject_and_never_resend(self):
        for self.mode in ("truncated", "wrong", "tool", "interrupt", "redirect"):
            rec = self.invoke()
            self.assertEqual(rec["state"], "needs_review", rec)
            self.assertNotIn("output", rec)
            self.assertEqual(self.invoke(), rec)
        self.assertEqual(len(self.calls), 5)

    def test_denied_before_post(self):
        self.assertEqual(self.invoke(before_prompt=lambda: False)["state"], "resource_waiting")
        self.file.chmod(0o644)
        self.assertEqual(self.invoke()["state"], "resource_waiting")
        self.assertFalse(self.calls)

    def test_endpoint_is_not_a_verified_model_or_reviewer(self):
        import public_model_data
        import goal_review
        self.assertIsNone(public_model_data.candidate({}, "bing.1", self.route, self.index["agent"]))
        registry = {"seats":{"menxia.1":{"bindings":[self.route]}}}
        self.assertEqual(goal_review.routes(registry, self.index, "menxia.1", "different"), [])

    def test_host_policy_and_funding_must_match(self):
        for replacement in ({"url":"http://example.org/run"}, {"model":"other"}, {"funding":"subscription"}):
            doc = {"agent":{"model":"writer", "funding":"free", "url":"https://example.org/run", **replacement}}
            self.file.write_text(json.dumps(doc))
            self.assertEqual(self.invoke()["state"], "resource_waiting")
        self.assertEqual(self.calls, [])

    def test_cancelled_before_dispatch(self):
        rec = self.invoke(cancel_check=lambda: True)
        self.assertEqual(rec["state"], "needs_review")
        self.assertEqual(self.calls, [])

    def test_ag_ui_can_complete_a_goal_step(self):
        import goal_runner
        import resource_config as cfg
        import time
        db = self.root / "tasks.json"
        store = goal_runner.ChannelTasks(db)
        store.create_channel("test", "muse.1", members=["bing.1"], channel_id="test")
        rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3],
                         sources={"version":1, "sources":[self.raw]})
        cfg.change(self.root, mr, rev, seat="bing.1", bindings=[self.route])
        goal = store.create_goal("test", dict(requestId="fixture", authorizationRef="local",
            originalInput="问题", objective="研究", boundaries="只读", acceptance="报告",
            expiresAt=time.time()+300, maxDispatches=1, retryDelaySec=30,
            steps=[dict(key="work", action="research", instruction="研究", seat="bing.1",
                        effort="min", dependsOn=[])]))
        report = goal_runner.tick(db, self.root, goal["id"])
        self.assertEqual(report["steps"][0]["state"], "review_required")
        self.assertEqual(len(self.calls), 1)
