"""Stage E Round 2 · 真实 goal_web（D 阶段服务）挂载 Stage E 路由的集成测试。

启动真实 backend/orca/goal_web.py 子进程（真实 owner key、真实 dist/ 主应用构建产物），验证：
- 既有静态首页与 /api/goal-control 行为不变（无密钥 403、有密钥可 list）；
- /api/stage-e/* 经同一 owner key 鉴权（错误密钥 / 跨源 Origin 403）；
- 提交目标 → 内核 → 动态工位 → bwrap 执行 → 视图与声明；SSE 实时推送；
- 主应用构建产物包含懒加载的 Stage E 分包。
运行：PYTHONPATH=backend python3 -m unittest stage_e.test_goal_web_mount -v
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class GoalWebMount(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.data = root / "data"
        cls.data.mkdir()
        cls.config = root / "goals.json"
        cls.config.write_text(json.dumps(dict(version=1, db=str(root / "db.sqlite"), dataDir=str(cls.data), goals=[])))
        cls.port = free_port()
        cls.proc = subprocess.Popen([sys.executable, str(REPO / "backend/orca/goal_web.py"), str(cls.config), "--port", str(cls.port)],
                                    cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        cls.base = "http://127.0.0.1:%d" % cls.port
        for _ in range(100):
            try:
                urllib.request.urlopen(cls.base + "/", timeout=1).read()
                break
            except Exception:
                if cls.proc.poll() is not None:
                    raise RuntimeError("goal_web exited: " + cls.proc.stdout.read())
                time.sleep(0.1)
        cls.key = (cls.data / ".goal-web-key").read_text().strip()

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)
        cls.tmp.cleanup()

    def call(self, method, path, body=None, key=None, origin=True, query=""):
        headers = {}
        if key is not None:
            headers["Authorization"] = "Bearer " + key
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
            if origin:
                headers["Origin"] = self.base
        req = urllib.request.Request(self.base + path + query, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw

    def test_01_existing_d_behaviour_unchanged(self):
        st, body = self.call("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(b"<", body if isinstance(body, bytes) else b"")
        st, _ = self.call("POST", "/api/goal-control", {"action": "list"})
        self.assertEqual(st, 403)
        st, body = self.call("POST", "/api/goal-control", {"action": "list"}, key=self.key)
        self.assertEqual(st, 200, body)

    def test_02_stage_e_auth_uses_owner_key(self):
        st, body = self.call("GET", "/api/stage-e/health")
        self.assertEqual(st, 200)
        self.assertEqual(body["service"], "stage-e-workbench")
        self.assertEqual(body["host"], "goal_web")
        self.assertEqual(self.call("GET", "/api/stage-e/workspaces")[0], 403)
        self.assertEqual(self.call("GET", "/api/stage-e/workspaces", key="wrong")[0], 403)
        self.assertEqual(self.call("POST", "/api/stage-e/goals", {"text": "x"}, key=self.key, origin=False)[0], 403)
        self.assertEqual(self.call("GET", "/api/stage-e/workspaces", key=self.key)[0], 200)

    def test_03_submit_goal_runs_real_pipeline_and_sse(self):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.request("GET", "/api/stage-e/events?token=" + self.key)
        sse = conn.getresponse()
        self.assertEqual(sse.status, 200)
        self.assertIn("text/event-stream", sse.getheader("Content-Type"))
        self.assertEqual(sse.fp.readline().strip(), b"event: hello")
        st, body = self.call("POST", "/api/stage-e/goals", {"text": "统计工作目录里的文本文件行数并独立核验结果"}, key=self.key)
        self.assertEqual(st, 200, body)
        gid = body["id"]
        self.assertTrue((self.data / "stage-e" / gid).is_dir(), "Stage E 工作区应位于 goal_web dataDir/stage-e")
        st, view = self.call("GET", "/api/stage-e/workspaces/" + gid, key=self.key)
        self.assertEqual(st, 200)
        self.assertIn("declaration", view)
        got = b""
        deadline = time.time() + 20
        while time.time() < deadline and b"event: change" not in got:
            got += sse.fp.readline()
        self.assertIn(b"event: change", got)
        sse.close()
        conn.close()
        st, ver = self.call("GET", "/api/stage-e/workspaces/%s/verify" % gid, key=self.key)
        self.assertEqual(st, 200)
        self.assertIn(ver.get("verdict"), ("PASS", "FAIL", "INCOMPLETE", "PENDING"))

    def test_04_main_app_bundle_lazy_loads_stage_e(self):
        index = (REPO / "dist/index.html").read_text()
        self.assertIn("assets/", index)
        chunks = list((REPO / "dist/assets").glob("WorkbenchApp-*.js"))
        self.assertTrue(chunks, "主应用构建应产出懒加载的 Stage E 分包")
        entry = [p for p in (REPO / "dist/assets").glob("*.js") if "stage-e-open" in p.read_text(errors="ignore")]
        self.assertTrue(entry, "主应用应包含生成式工作台入口")
        st, body = self.call("GET", "/")
        self.assertEqual(st, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
