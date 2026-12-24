"""T-19 zero-LLM tests: pure read-only GET views, accurate goal token summary from per-call receipts,
unknown cost stays unknown, and authorized mutations still persist state, declarations and ledger."""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
sys.path.insert(0, str(BACKEND))

from stage_e import handoff, ledger, model_bridge, token_summary  # noqa: E402
from stage_e.orchestrator import Workbench  # noqa: E402
from stage_e.test_round6_environment import ToolStubServer, tc  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def req(url, method="GET", headers=None, body=None):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def snapshot(*roots):
    out = {}
    for root in roots:
        root = Path(root)
        if not root.exists():
            out[str(root)] = None
            continue
        for p in sorted(root.rglob("*")):
            st = p.stat()
            out[str(p)] = (p.is_dir(), st.st_mtime_ns, st.st_size,
                           hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "")
    return out


def env_script(idx, body):
    if idx == 0:
        return {"role": "assistant", "content": "", "tool_calls": [
            tc("c1", "write_file", {"path": "calc.py", "content": "def add(a, b): return a + b\nprint(add(2, 3))\n"}),
            tc("c2", "run_sandbox", {"command": "python3 calc.py"})]}
    return {"role": "assistant", "content": "", "tool_calls": [tc("c3", "finish", {
        "summary": "已创建 calc.py 并验证。", "deliverables": ["calc.py"]})]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="stage-f-t19-"))
        self.old = dict(os.environ)
        os.environ.pop("STAGE_E_TEST_API_KEY", None)
        os.environ["GENAI_SPANS_DB"] = str(self.tmp / "genai-spans.sqlite3")
        os.environ["CONSOLE_DATA_DIR"] = str(self.tmp / "data")
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(self.tmp / "missing-route.json")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)


class TokenSummary(Base):
    def env_goal(self, funding="user_authorized_test"):
        stub = ToolStubServer(env_script)
        self.addCleanup(stub.close)
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub.route_file(self.tmp / "route.json", funding=funding))
        wb = Workbench(self.tmp / "wb")
        v = wb.submit("写一个 calc.py 计算 2+3 并验证", execution_mode="environment")
        return wb, v, stub

    def test_nested_usage_and_receipts_give_exact_totals(self):
        wb, v, stub = self.env_goal()
        gid = v["id"]
        m = wb.meta(gid)
        self.assertTrue(all("usage" in c and "promptTokens" not in c for c in m["modelCalls"]))  # nested shape
        self.assertTrue((wb.gdir(gid) / "unified-receipts.jsonl").is_file())
        n = len(stub.calls)
        row = ledger.read_goal(gid)
        self.assertEqual(row["model_calls"], n)
        self.assertEqual(row["prompt_tokens"], 120 * n)
        self.assertEqual(row["completion_tokens"], 45 * n)
        self.assertEqual(row["cost_known"], 0)
        self.assertIsNone(row["cost_micros"])
        self.assertFalse(v["cost"]["known"])
        self.assertIsNone(v["cost"]["spentMicros"])

    def test_receipts_only_goal_without_model_calls(self):
        wb, v, stub = self.env_goal()
        gid = v["id"]
        m = wb.meta(gid)
        n = len(m["modelCalls"])
        m["modelCalls"] = []  # historical goal whose calls live only in per-call receipts
        summ = token_summary.call_summary(m, wb.gdir(gid))
        self.assertEqual((summ["modelCalls"], summ["promptTokens"], summ["completionTokens"]), (n, 120 * n, 45 * n))
        ledger.sync_goal(m, gdir=wb.gdir(gid))
        row = ledger.read_goal(gid)
        self.assertEqual((row["model_calls"], row["prompt_tokens"], row["completion_tokens"]), (n, 120 * n, 45 * n))
        self.assertEqual(row["cost_known"], 0)
        self.assertIsNone(row["cost_micros"])
        self.assertFalse(handoff.cost_facts(m, wb.gdir(gid))["known"])

    def test_flat_shape_and_unknown_usage(self):
        flat = {"goalId": "g-x", "modelCalls": [{"promptTokens": 10, "completionTokens": 3, "usageKnown": True, "spanId": "a"},
                                                {"promptTokens": 5, "completionTokens": 2, "usageKnown": True, "spanId": "b"}]}
        s = token_summary.call_summary(flat)
        self.assertEqual((s["modelCalls"], s["promptTokens"], s["completionTokens"]), (2, 15, 5))
        unknown = {"goalId": "g-y", "modelCalls": [{"usage": {"prompt_tokens": 10, "completion_tokens": 3}},
                                                   {"usage": None, "invocationId": "z"}]}
        s = token_summary.call_summary(unknown)
        self.assertEqual(s["modelCalls"], 2)
        self.assertIsNone(s["promptTokens"])
        self.assertIsNone(s["completionTokens"])
        legacy = {"goalId": "g-z", "modelCalls": [{"promptTokens": 7, "completionTokens": 1}]}  # old flat without usageKnown
        self.assertEqual(token_summary.call_summary(legacy)["promptTokens"], 7)
        self.assertEqual(token_summary.call_summary({"goalId": "g-0"})["modelCalls"], 0)

    def test_receipts_deduplicate_with_model_calls(self):
        g = self.tmp / "g"
        g.mkdir()
        (g / "unified-receipts.jsonl").write_text(json.dumps({"invocationId": "i1", "promptTokens": 9, "completionTokens": 4,
                                                             "costKnown": False}) + "\n")
        m = {"goalId": "g-d", "modelCalls": [{"invocationId": "i1", "usage": {"prompt_tokens": 9, "completion_tokens": 4}}]}
        s = token_summary.call_summary(m, g)
        self.assertEqual((s["modelCalls"], s["promptTokens"], s["completionTokens"]), (1, 9, 4))
        self.assertTrue(s["anyUnknownCost"])


class PureGet(Base):
    def start(self, kind):
        port = free_port()
        if kind == "standalone":
            cmd = [sys.executable, "-m", "stage_e.server", "--port", str(port), "--workspace", str(self.tmp / "wb"),
                   "--token", "t19-token"]
            cwd, key = BACKEND, "t19-token"
        else:
            data = self.tmp / "data"
            data.mkdir(exist_ok=True)
            cfg = self.tmp / "goals.json"
            cfg.write_text(json.dumps(dict(version=1, db=str(self.tmp / "db.sqlite"), dataDir=str(data), goals=[])))
            cmd, cwd = [sys.executable, str(BACKEND / "orca/goal_web.py"), str(cfg), "--port", str(port)], BACKEND.parent
        env = dict(os.environ, PYTHONPATH=str(BACKEND))
        proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(lambda: (proc.terminate(), proc.wait(timeout=10)))
        base = "http://127.0.0.1:%d" % port
        for _ in range(150):
            try:
                urllib.request.urlopen(base + "/api/stage-e/health", timeout=1).read()
                break
            except urllib.error.HTTPError:
                break
            except Exception:
                threading.Event().wait(0.1)
        if kind != "standalone":
            key = (self.tmp / "data" / ".goal-web-key").read_text().strip()
        return base, {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                      "Origin": "http://127.0.0.1:%d" % port}

    def purity(self, kind, environment):
        stub = None
        if environment:
            stub = ToolStubServer(env_script)
            self.addCleanup(stub.close)
            os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub.route_file(self.tmp / "route.json"))
        base, h = self.start(kind)
        body = {"text": "写一个 calc.py 计算 2+3 并验证"}
        if environment:
            body["executionMode"] = "environment"
        code, v = req(base + "/api/stage-e/goals", "POST", h, body)
        self.assertEqual(code, 200, v)
        gid = v["id"]
        roots = [self.tmp / "wb", self.tmp / "data"]
        db = Path(os.environ["GENAI_SPANS_DB"])
        calls_before = len(stub.calls) if stub else 0
        before = snapshot(*roots)
        db_before = (db.stat().st_mtime_ns, hashlib.sha256(db.read_bytes()).hexdigest()) if db.exists() else None
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True) if db.exists() else None
        rows_before = conn.execute("SELECT goal_id, updated_at, model_calls, prompt_tokens FROM stage_e_goals").fetchall() if conn else None
        paths = [f"/api/stage-e/workspaces/{gid}", "/api/stage-e/workspaces", f"/api/stage-e/workspaces/{gid}/verify"]
        for _ in range(6):
            for p in paths:
                code, got = req(base + p, headers=h)
                self.assertEqual(code, 200, (p, got))
                if p.endswith(gid):
                    self.assertIn(got["provenance"]["declaration"]["origin"], ("model", "fallback"))
                    if not environment:
                        self.assertEqual(got["provenance"]["declaration"]["origin"], "fallback")
        after = snapshot(*roots)
        diffs = [k for k in set(after) | set(before) if after.get(k) != before.get(k)]
        self.assertEqual(diffs, [], "GET changed files")
        db_after = (db.stat().st_mtime_ns, hashlib.sha256(db.read_bytes()).hexdigest()) if db.exists() else None
        self.assertEqual(db_after, db_before, "GET changed SQLite ledger")
        if conn:
            self.assertEqual(conn.execute("SELECT goal_id, updated_at, model_calls, prompt_tokens FROM stage_e_goals").fetchall(), rows_before)
            conn.close()
        if stub:
            self.assertEqual(len(stub.calls), calls_before, "GET triggered model calls")

    def test_standalone_local_goal_repeated_get_is_pure(self):
        self.purity("standalone", False)

    def test_standalone_environment_goal_repeated_get_is_pure(self):
        self.purity("standalone", True)

    def test_goal_web_local_goal_repeated_get_is_pure(self):
        self.purity("goal_web", False)

    def test_goal_web_environment_goal_repeated_get_is_pure(self):
        self.purity("goal_web", True)

    def test_get_never_calls_model_even_when_declaration_missing(self):
        stub = ToolStubServer(env_script)
        self.addCleanup(stub.close)
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(stub.route_file(self.tmp / "route.json"))
        wb = Workbench(self.tmp / "wb2")
        v = wb.submit("整理本周工作清单")
        gid = v["id"]
        for f in ("model-declaration.json", "presentation.json", "integrity-view-cache.json"):
            (wb.gdir(gid) / f).unlink(missing_ok=True)
        boom = mock.Mock(side_effect=AssertionError("model call attempted during GET"))
        before = snapshot(self.tmp / "wb2")
        with mock.patch.object(model_bridge, "declare_with_model", boom), \
                mock.patch.object(model_bridge, "plan_with_model", boom), \
                mock.patch.object(model_bridge, "_chat", boom, create=True):
            for _ in range(5):
                got = wb.view(gid, persist=False)
        boom.assert_not_called()
        self.assertEqual(got["provenance"]["declaration"]["origin"], "fallback")
        after = snapshot(self.tmp / "wb2")
        self.assertEqual([k for k in set(after) | set(before) if after.get(k) != before.get(k)], [])


class MutationsStillPersist(Base):
    def test_mutations_persist_declaration_and_ledger(self):
        wb = Workbench(self.tmp / "wb")
        v = wb.submit("整理本周工作清单")
        gid = v["id"]
        self.assertTrue((wb.gdir(gid) / "presentation.json").is_file())
        row = ledger.read_goal(gid)
        self.assertIsNotNone(row)
        self.assertEqual(row["model_calls"], 0)
        from stage_e import control
        (wb.gdir(gid) / "presentation.json").unlink()
        rv = control.replan(wb, gid, "整理本周工作清单并标注优先级")
        self.assertTrue(rv["ok"], rv)
        self.assertEqual(wb.meta(gid)["text"], "整理本周工作清单并标注优先级")
        self.assertEqual(ledger.read_goal(gid)["goal_text"], "整理本周工作清单并标注优先级")
        self.assertTrue((wb.gdir(gid) / "presentation.json").is_file(), "mutation regenerates saved declaration")
        self.assertTrue((wb.gdir(gid) / "presentation.json").is_file())
        read = wb.view(gid, persist=False)
        self.assertEqual(read["status"], rv["view"]["status"])


if __name__ == "__main__":
    unittest.main()
