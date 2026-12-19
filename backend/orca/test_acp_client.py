#!/usr/bin/env python3
"""acp_client 离线测试: 假 ACP agent (本地子进程) 演全链路, 不联网不烧额度。
跑: python3 -m unittest test_acp_client -v   (在 backend/orca 目录)
真探证据见 ACP-REPORT.md / acp-live.json, 本文件只验客户端逻辑。
"""
import json, sys, tempfile, textwrap, time, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import acp_client as ac

FAKE = textwrap.dedent("""
    import json, sys
    mode = sys.argv[1]
    model = {"id": "model", "currentValue": "big/expensive-1",
             "options": [{"value": "big/expensive-1"},
                         {"value": "big/flash-mini-free"}]}
    authed = mode != "need-auth"
    for ln in sys.stdin:
        m = json.loads(ln)
        mid, meth = m.get("id"), m.get("method")
        def send(o): print(json.dumps(o), flush=True)
        if meth == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "fake", "version": "0"},
                "authMethods": ([{"id": "fake-api-key"}]
                                if mode == "need-auth" else [])}})
        elif meth == "authenticate":
            authed = True
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif meth == "session/new":
            if not authed:
                send({"jsonrpc": "2.0", "id": mid, "error":
                      {"code": -32000, "message": "auth required"}})
            else:
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "sessionId": "s1", "configOptions": [model]}})
                if mode == "queue-flood":
                    for i in range(10000):
                        send({"jsonrpc": "2.0", "method": "unrelated",
                              "params": {"sequence": i}})
        elif meth == "session/set_config_option":
            if mode == "switch-fail":
                send({"jsonrpc": "2.0", "id": mid, "error":
                      {"code": -32602, "message": "no such model"}})
            else:
                model = dict(model, currentValue=m["params"]["value"])
                send({"jsonrpc": "2.0", "id": mid, "result":
                      {"configOptions": [model]}})
        elif meth == "session/prompt":
            if mode in ("unicode-boundary", "unicode-over", "update-flood",
                        "frame-over"):
                if mode in ("unicode-boundary", "unicode-over"):
                    text = "你好" if mode == "unicode-boundary" else "你好!"
                    send({"jsonrpc": "2.0", "method": "session/update",
                          "params": {"sessionId": "s1", "update": {
                              "sessionUpdate": "agent_message_chunk",
                              "content": {"type": "text", "text": text}}}})
                elif mode == "update-flood":
                    for i in range(4):
                        send({"jsonrpc": "2.0", "method": "session/update",
                              "params": {"sessionId": "s1", "update": {
                                  "sessionUpdate": "tool_call_update",
                                  "content": {"sequence": i}}}})
                else:
                    send({"jsonrpc": "2.0", "method": "unrelated",
                          "params": {"padding": "x" * 1024}})
                send({"jsonrpc": "2.0", "id": mid,
                      "result": {"stopReason": "end_turn"}})
                continue
            # 先反向要权限 (客户端必须拒绝), 再流式回 ok
            send({"jsonrpc": "2.0", "id": 99,
                  "method": "session/request_permission",
                  "params": {"sessionId": "s1", "options": [
                      {"optionId": "allow", "kind": "allow_once"},
                      {"optionId": "deny", "kind": "reject_once"}]}})
            resp = json.loads(sys.stdin.readline())
            assert resp["result"]["outcome"] == \\
                {"outcome": "selected", "optionId": "deny"}, resp
            send({"jsonrpc": "2.0", "method": "session/update",
                  "params": {"sessionId": "s1", "update": {
                      "sessionUpdate": "agent_message_chunk",
                      "content": {"type": "text", "text": "ok"}}}})
            send({"jsonrpc": "2.0", "id": mid,
                  "result": {"stopReason": "end_turn"}})
""")


class FakeProvider(ac.Provider):
    pass


def fake(mode="ok", strict=None, no_auto_auth=False):
    fd, path = tempfile.mkstemp(suffix=".py")
    Path(path).write_text(FAKE)
    return ac.Provider("fake", "Fake", [sys.executable, path, mode],
                       strict_free_model=strict, no_auto_auth=no_auto_auth)


class TestChooseModel(unittest.TestCase):
    def test_strict_free_wins(self):
        p = ac.Provider("x", "X", ["x"], strict_free_model="a/free-1")
        self.assertEqual(ac.choose_model(p, None), "a/free-1")

    def test_prefers_cheap(self):
        p = ac.Provider("x", "X", ["x"])
        opt = {"currentValue": "big/expensive-1",
               "options": [{"value": "big/expensive-1"},
                           {"value": "big/flash-1"}]}
        self.assertEqual(ac.choose_model(p, opt), "big/flash-1")

    def test_already_cheap_no_switch(self):
        p = ac.Provider("x", "X", ["x"])
        opt = {"currentValue": "big/flash-1",
               "options": [{"value": "big/expensive-1"}]}
        self.assertIsNone(ac.choose_model(p, opt))

    def test_no_cheap_no_switch_never_upgrade(self):
        p = ac.Provider("x", "X", ["x"])
        opt = {"currentValue": "big/expensive-1",
               "options": [{"value": "big/more-expensive-2"}]}
        self.assertIsNone(ac.choose_model(p, opt))

    def test_grouped_options(self):
        p = ac.Provider("x", "X", ["x"])
        opt = {"currentValue": "big/expensive-1",
               "options": [{"group": "g",
                            "options": [{"value": "big/mini-1"}]}]}
        self.assertEqual(ac.choose_model(p, opt), "big/mini-1")


class TestProbeFlow(unittest.TestCase):
    def test_full_flow_permission_rejected(self):
        r = ac.probe(fake(), timeout=10)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["stage"], "done")
        self.assertEqual(r["streamedText"], "ok")
        self.assertEqual(r["permissionRequests"], 1)
        self.assertEqual(r["currentModel"], "big/flash-mini-free")
        self.assertEqual(r["stopReason"], "end_turn")

    def test_auth_retry(self):
        r = ac.probe(fake("need-auth"), timeout=10)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["authMethodTried"], "fake-api-key")

    def test_no_auto_auth_never_authenticates(self):
        # agy/mcode 口径: session/new 失败也不自动 authenticate,
        # fail-closed 报错且不留 authMethodTried。
        r = ac.probe(fake("need-auth", no_auto_auth=True), timeout=10)
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["stage"], "session/new")
        self.assertNotIn("authMethodTried", r)
        self.assertIn("auto-authenticate is disabled", r["err"])

    def test_strict_free_switch_fail_never_prompts(self):
        r = ac.probe(fake("switch-fail", strict="a/free-1"), timeout=10)
        self.assertFalse(r["ok"])
        self.assertEqual(r["stage"], "session/set_config_option")
        self.assertNotIn("streamedText", r)

    def test_missing_binary(self):
        r = ac.probe(ac.Provider("x", "X", [None, "acp"]))
        self.assertFalse(r["ok"])
        self.assertEqual(r["stage"], "spawn")

    def test_no_prompt_mode(self):
        r = ac.probe(fake(), do_prompt=False, timeout=10)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["stage"], "done-no-prompt")

    def test_seven_providers_registered(self):
        names = [p.name for p in ac.providers()]
        self.assertEqual(names, ["opencode", "gemini", "qoder-cn",
                                 "mcode", "agy", "codex", "claude"])
        agy = [p for p in ac.providers() if p.name == "agy"][0]
        self.assertEqual(agy.argv[1:], ["acp"])
        by_name = {p.name: p for p in ac.providers()}
        self.assertTrue(by_name["agy"].no_auto_auth)
        self.assertTrue(by_name["mcode"].no_auto_auth)


class TestAcpResponseLimits(unittest.TestCase):
    def open_client(self, mode):
        temp = tempfile.TemporaryDirectory()
        script = Path(temp.name) / "fake_acp.py"
        script.write_text(FAKE)
        client = ac.AcpClient([sys.executable, str(script), mode], cwd=temp.name)
        return client, temp

    def initialize(self, client):
        init = client.call("initialize", {"protocolVersion": 1}, 5)
        self.assertNotIn("error", init or {})

    def prompt(self, client):
        client.bound_session_id = "s1"
        return client.call("session/prompt", {"sessionId": "s1", "prompt": []}, 5)

    def test_utf8_text_at_exact_byte_limit_is_accepted(self):
        with patch.object(ac, "MAX_ACP_RESPONSE_BYTES", 6):
            client, temp = self.open_client("unicode-boundary")
            try:
                self.initialize(client)
                reply = self.prompt(client)
                self.assertEqual(reply["result"]["stopReason"], "end_turn")
                self.assertEqual("".join(client.text_parts), "你好")
                self.assertEqual(client.response_text_bytes, 6)
                self.assertFalse(client.cancel_requested)
            finally:
                client.close()
                temp.cleanup()

    def test_utf8_text_over_limit_fails_without_becoming_user_cancel(self):
        with patch.object(ac, "MAX_ACP_RESPONSE_BYTES", 6):
            client, temp = self.open_client("unicode-over")
            try:
                self.initialize(client)
                reply = self.prompt(client)
                self.assertIn("byte limit", reply["error"]["message"])
                self.assertEqual(client.text_parts, [])
                self.assertFalse(client.cancel_requested)
            finally:
                client.close()
                temp.cleanup()

    def test_update_count_overflow_fails_closed(self):
        with patch.object(ac, "MAX_ACP_UPDATES", 2):
            client, temp = self.open_client("update-flood")
            try:
                self.initialize(client)
                reply = self.prompt(client)
                self.assertIn("update count", reply["error"]["message"])
                self.assertEqual(len(client.updates), 2)
                self.assertFalse(client.cancel_requested)
            finally:
                client.close()
                temp.cleanup()

    def test_oversized_json_rpc_frame_fails_closed(self):
        with patch.object(ac, "MAX_ACP_FRAME_CHARS", 512):
            client, temp = self.open_client("frame-over")
            try:
                self.initialize(client)
                reply = self.prompt(client)
                self.assertIn("frame exceeded", reply["error"]["message"])
                self.assertFalse(client.cancel_requested)
            finally:
                client.close()
                temp.cleanup()

    def test_response_queue_overflow_remains_bounded_and_fails_closed(self):
        with patch.object(ac, "MAX_ACP_QUEUED_MESSAGES", 1):
            client, temp = self.open_client("queue-flood")
            try:
                self.initialize(client)
                session_reply = client.call("session/new", {"cwd": temp.name}, 5)
                deadline = time.time() + 3
                while client._reader_error is None and time.time() < deadline:
                    time.sleep(0.01)
                self.assertIn("queue exceeded", client._reader_error or "")
                self.assertLessEqual(client.q.qsize(), 1)
                if not (isinstance(session_reply, dict) and session_reply.get("error")):
                    reply = self.prompt(client)
                    self.assertIn("queue exceeded", reply["error"]["message"])
                self.assertFalse(client.cancel_requested)
            finally:
                client.close()
                temp.cleanup()


if __name__ == "__main__":
    unittest.main()
