"""Zero-LLM tests: project_ro_dir config, deliverable view, honest labels, costBasis."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "orca"))


class ConfigProjectRo(unittest.TestCase):
    def write(self, extra):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        cfg = {"version": 1, "db": str(root / "db.sqlite"), "dataDir": str(root / "data"), "goals": []}
        cfg.update(extra)
        path = root / "config.json"
        path.write_text(json.dumps(cfg))
        return path

    def test_project_ro_dir_accepted_and_non_string_rejected(self):
        import goal_queue
        ok = goal_queue.read_config(self.write({"project_ro_dir": "/workspace/gong-cheng-kong-zhi-tai"}))
        self.assertEqual(ok["project_ro_dir"], "/workspace/gong-cheng-kong-zhi-tai")
        empty = goal_queue.read_config(self.write({"project_ro_dir": ""}))
        self.assertEqual(empty["project_ro_dir"], "")
        with self.assertRaises(ValueError):
            goal_queue.read_config(self.write({"project_ro_dir": 1}))
        with self.assertRaises(ValueError):
            goal_queue.read_config(self.write({"unknown_key": "x"}))


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class LiveFrictionViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        data = root / "data"
        data.mkdir()
        cfg = root / "goals.json"
        cfg.write_text(json.dumps(dict(version=1, db=str(root / "db.sqlite"), dataDir=str(data), goals=[],
                                       project_ro_dir="")))
        cls.port = free_port()
        env = {k: v for k, v in os.environ.items() if k != "STAGE_E_TEST_API_KEY"}
        env.pop("STAGE_E_MODEL_ROUTE_FILE", None)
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
        else:
            raise RuntimeError("server did not start")
        cls.key = (data / ".goal-web-key").read_text().strip()
        cls.data = data

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)
        cls.tmp.cleanup()

    def submit(self, capability, outputs, inp):
        proposal = {"participants": [{"id": "a", "form": "temporary_executor"}], "units": [{
            "id": "w", "kind": "work", "purpose": "friction", "participant": "a", "produces": [Path(outputs[0]).name],
            "run": {"capabilityId": capability, "outputs": outputs, "input": inp}}]}
        body = json.dumps({"text": "friction", "proposal": proposal}).encode()
        req = urllib.request.Request(self.base + "/api/stage-e/goals", data=body, method="POST",
                                     headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json",
                                              "Origin": self.base})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())

    def view(self, gid):
        req = urllib.request.Request(self.base + f"/api/stage-e/workspaces/{gid}",
                                     headers={"Authorization": "Bearer " + self.key})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())

    def test_write_only_and_command_labels_deliverable_cost_basis(self):
        w = self.submit("fn.fs.write", ["work/__GOALID__/note.md"],
                        {"path": "work/__GOALID__/note.md", "content": "prewritten-line"})
        self.assertEqual(w["status"], "completed", w.get("log"))
        wv = self.view(w["goalId"])
        self.assertTrue(wv["deliverable"]["present"], wv["deliverable"])
        self.assertEqual(wv["deliverable"]["path"], f"work/{w['goalId']}/note.md")
        self.assertEqual(wv["deliverable"]["sizeBytes"], len("prewritten-line"))
        self.assertIn("prewritten-line", wv["deliverable"]["text"])
        self.assertIn("仅写入文件，未执行命令校验", wv["verdictLabel"])
        self.assertNotIn("真实任务通过", wv["verdictLabel"])
        self.assertEqual(wv["costBasis"], "local_zero_cost")
        self.assertEqual(wv["cost"]["spentMicros"], 0)

        c = self.submit("cmd.python3", ["work/__GOALID__/out.md"],
                        {"args": ["-c", "from pathlib import Path\np=Path('work/__GOALID__/out.md')\np.parent.mkdir(parents=True, exist_ok=True)\np.write_text('command-report')\n"]})
        self.assertEqual(c["status"], "completed", c.get("log"))
        cv = self.view(c["goalId"])
        caps = [r.get("capabilityId") for r in cv["runtime"]["receipts"]]
        self.assertIn("cmd.python3", caps)
        self.assertTrue(cv["deliverable"]["present"], cv["deliverable"])
        self.assertEqual(cv["deliverable"]["sizeBytes"], len("command-report"))
        self.assertIn("真实任务通过", cv["verdictLabel"])
        self.assertNotIn("仅写入文件", cv["verdictLabel"])
        self.assertEqual(cv["costBasis"], "local_zero_cost")

    def test_cost_basis_keeps_unknown_model_cost_null(self):
        from stage_e.handoff import cost_facts
        unknown = cost_facts({"provenance": {"origin": "model"}, "modelCalls": [{"id": "m1"}], "receipts": {}})
        self.assertIsNone(unknown["spentMicros"])
        self.assertFalse(unknown["known"])
        local = cost_facts({"provenance": {"origin": "local_deterministic"}, "receipts": {
            "a": {"capabilityId": "cmd.python3"}}})
        self.assertEqual(local["spentMicros"], 0)
        self.assertTrue(local["known"])
