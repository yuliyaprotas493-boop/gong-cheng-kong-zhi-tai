"""protocol test harness —— 仅用于自动化协议契约测试的本地 OpenAI-compatible HTTP 桩。

它不是大模型，也不产生任何智能输出：按脚本顺序返回预设响应，用来验证 Stage E 模型桥的
HTTP 请求/响应、校验纠错回传、超时/错误回退与 $0 预算拦截。任何经由它的结果都标记
protocolTestHarness=true，界面与报告中显示为 protocol_test_harness，绝不冒充真实模型。
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ProtocolHarness:
    def __init__(self, script: list):
        self.script = list(script)  # 每项: dict(content) | {"status": 500} | {"delay": s, "content": ...}
        self.requests: list = []
        self.responder = None  # 可选: responder(request_body) -> content；用于按请求内容返回
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.requests.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization")})
                if outer.responder is not None:
                    step = {"content": outer.responder(body)}
                else:
                    step = outer.script.pop(0) if outer.script else {"content": "{}"}
                if step.get("delay"):
                    time.sleep(step["delay"])
                if step.get("status", 200) != 200:
                    self.send_response(step["status"])
                    self.end_headers()
                    self.wfile.write(b'{"error":"harness"}')
                    return
                content = step.get("content", "{}")
                if not isinstance(content, str):
                    content = json.dumps(content, ensure_ascii=False)
                data = json.dumps({"model": "protocol-harness", "choices": [{"message": {"role": "assistant", "content": content}}],
                                   "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return "http://127.0.0.1:%d/v1" % self.srv.server_port

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()

    def route_file(self, path, **over):
        route = {"id": "harness", "adapter": "openai-compatible", "baseUrl": self.base_url, "model": "protocol-harness",
                 "funding": "free", "protocolTestHarness": True, "timeoutSec": 5}
        route.update(over)
        path.write_text(json.dumps({"sources": [route]}), encoding="utf-8")
        return path
