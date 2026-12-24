"""Stage E 集成 · 全链路端到端测试（真实 genkernel / genorg / gen-runtime bwrap / 连续性胶囊 / HTTP+SSE）。

运行：PYTHONPATH=backend python3 -m unittest stage_e.test_e2e_workbench -v
不调用模型、不联网、不产生费用。
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from stage_e import control, handoff  # noqa: E402
from stage_e.orchestrator import Workbench  # noqa: E402

GOAL = "比较方案A、方案B和方案C的本地检索效果，给出选型建议，定稿前请我确认"


def units(view):
    return {u["id"]: u for u in view["kernel"]["units"]}


class FullChain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stage-e-e2e-")
        self.wb = Workbench(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_full_chain_with_decision_pause_and_cold_handoff(self):
        v = self.wb.submit(GOAL)
        gid = v["id"]
        # 1) 内核编译准入，结构来自目标内容（比较形态：3 个并行测量 + 审批 + 交付 + 独立复核）
        self.assertEqual(v["kernel"]["verdict"], "admitted")
        self.assertEqual(v["shape"], "compare")
        u = units(v)
        self.assertEqual(set(u), {"intake", "probe-1", "probe-2", "probe-3", "decide", "deliver", "review"})
        self.assertGreaterEqual(v["kernel"]["waveCount"], 4)
        # 2) 组织：动态工位、属主锁互不重叠、授权席位
        st = {s["key"]: s for s in v["organization"]["stations"]}
        self.assertEqual(set(st), {"执笔者", "比较者", "复核者"})
        self.assertEqual(st["复核者"]["authoritySeat"], "xing.1")
        # 3) 第一波在真实 bwrap 沙箱执行，停在审批
        self.assertEqual(v["status"], "awaiting_decision")
        for p in ("probe-1", "probe-2", "probe-3"):
            self.assertEqual(u[p]["state"], "done")
            self.assertEqual(u[p]["sandbox"], "bwrap")
            self.assertGreater(u[p]["peakTreeRssKb"], 0)
        self.assertEqual(u["deliver"]["state"], "pending")
        self.assertEqual(v["pendingDecisionCount"], 1)
        attempts = dict(self.wb.meta(gid)["attempts"])
        # 4) 暂停 / 恢复
        self.assertTrue(control.pause(self.wb, gid)["paused"])
        self.assertFalse(control.resume_goal(self.wb, gid)["paused"])
        # 5) 暂停状态下审批通过：决定落定，但保持暂停，剩余波次留给新会话
        control.pause(self.wb, gid)
        v = control.decide(self.wb, gid, "d-decide", "approved")
        self.assertTrue(v["paused"])
        self.assertEqual(units(v)["decide"]["state"], "done")
        self.assertEqual(units(v)["deliver"]["state"], "pending")
        self.assertTrue((Path(self.tmp) / gid / "files" / "work" / gid / "decision.json").is_file())
        # 6) 跨会话冷启动接手
        h = handoff.cold_handoff(self.wb, gid)
        e = h["handoff"]
        self.assertTrue(e["chainOk"])
        self.assertEqual(e["drift"], [])
        self.assertFalse(e["userExplanationRequired"])
        self.assertNotEqual(e["fromSession"], e["toSession"])
        self.assertEqual(e["rerunCompletedUnits"], [])
        self.assertEqual(h["status"], "paused")  # 暂停状态随现场保留
        fresh = Workbench(self.tmp)  # 新会话实例
        v = control.resume_goal(fresh, gid)
        # 7) 新会话跑完剩余波次，产出真实交付物并通过独立复核
        self.assertEqual(v["status"], "completed")
        u = units(v)
        self.assertEqual(u["deliver"]["sandbox"], "bwrap")
        self.assertEqual(u["review"]["state"], "done")
        self.assertTrue(v["deliverable"]["present"])
        self.assertIn(GOAL, v["deliverable"]["text"])
        self.assertTrue(json.loads(v["deliverable"]["review"])["passed"])
        after = fresh.meta(gid)["attempts"]
        for k, n in attempts.items():
            self.assertEqual(after[k], n, "已完成单元被重做: " + k)
        self.assertTrue(all(s["state"] == "done" for s in v["organization"]["stations"]))
        # 8) 第 5 路独立核验
        rep = handoff.independent_verify(fresh, gid)
        self.assertEqual(rep["verdict"], "PASS", rep["failing"])
        self.assertEqual(rep["workbench"]["extraPaidSpendUsd"], 0)
        self.assertEqual(rep["workbench"]["remoteRefs"]["origin/task/d3-muse-validation"][:7], "7709819")
        print("\n[verify]", json.dumps(rep["workbench"], ensure_ascii=False))
        res = next(c for c in rep["checks"] if c["name"] == "resources")
        print("[resources]", json.dumps(res, ensure_ascii=False))

    def test_different_goals_generate_different_structures(self):
        a = self.wb.submit("修复脚本在空输入时崩溃的问题")
        b = self.wb.submit("写一首关于冬天的诗")
        c = self.wb.submit(GOAL)
        shapes = {a["shape"], b["shape"], c["shape"]}
        self.assertEqual(shapes, {"engineering", "creative", "compare"})
        ids = [tuple(u["id"] for u in x["kernel"]["units"]) for x in (a, b, c)]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(a["status"], "completed")
        self.assertEqual(b["status"], "completed")

    def test_question_answer_reject_and_replan_keep_completed(self):
        v = self.wb.submit("整理会议内容成清单，并问我侧重什么")
        gid = v["id"]
        self.assertEqual(v["status"], "awaiting_decision")
        self.assertTrue(v["decisions"][0]["question"])
        with self.assertRaises(ValueError):
            control.decide(self.wb, gid, "d-decide", "answered", "  ")
        v = control.decide(self.wb, gid, "d-decide", "answered", "侧重待办事项")
        self.assertEqual(v["status"], "completed")
        self.assertIn("侧重待办事项", (Path(self.tmp) / gid / "files" / "work" / gid / "decision.json").read_text("utf-8"))
        r = control.replan(self.wb, gid, "整理会议内容成清单，侧重待办，并补充负责人")
        self.assertTrue(r["ok"], r.get("errors"))
        self.assertIn("intake", r["retained"])
        v = self.wb.submit(GOAL)
        v = control.decide(self.wb, v["id"], "d-decide", "rejected")
        self.assertEqual(v["status"], "blocked")
        self.assertEqual(units(v)["decide"]["state"], "cancelled")
        self.assertEqual(units(v)["deliver"]["state"], "pending")
        self.assertFalse(v["deliverable"]["present"])

    def test_kernel_rejects_tampered_or_cyclic_external_proposal(self):
        bad = {"participants": [{"id": "x", "form": "temporary_executor"}],
               "units": [{"id": "a", "purpose": "p", "capability": "cmd.python3", "participant": "x", "dependsOn": ["a"],
                          "acceptance": ["acceptance"]}], "stations": []}
        v = self.wb.submit("任意目标", proposal=bad)
        self.assertEqual(v["status"], "rejected")
        self.assertIn("self_dependency", json.dumps(v["kernel"]["errors"]))

    def test_unknown_outcome_is_not_replayed(self):
        v = self.wb.submit(GOAL)
        gid = v["id"]
        m = self.wb.meta(gid)
        # 模拟执行中崩溃：decide 之后的 deliver 已 started 但结果不明
        control.decide(self.wb, gid, "d-decide", "approved")  # 先完成，便于构造；改为直接标记 unknown
        m = self.wb.meta(gid)
        self.assertEqual(m["status"], "completed")
        # 用一个新目标：让运行时留下 started 而无回执的调用，接手时必须判为 unknown 且不重放
        v2 = self.wb.submit(GOAL)
        g2 = v2["id"]
        rt = Path(self.tmp) / g2 / "runtime" / "started"
        rt.mkdir(parents=True, exist_ok=True)
        (rt / f"{g2}.deliver.a1").write_text("")
        from stage_e import execution
        self.assertEqual(execution.read_receipt(f"{g2}.deliver.a1", Path(self.tmp) / g2 / "runtime")["status"], "unknown")
        m2 = self.wb.meta(g2)
        m2["status"] = "running"
        self.wb.apply_receipts(m2, [{"unitId": "decide", "outcome": "started"}, {"unitId": "decide", "outcome": "done"},
                                    {"unitId": "deliver", "outcome": "started"}, {"unitId": "deliver", "outcome": "unknown"}])
        m2["decisions"]["d-decide"]["state"] = "approved"
        self.wb.save(m2)
        self.wb.advance(g2)
        m2 = self.wb.meta(g2)
        self.assertEqual(m2["status"], "needs_reconcile")
        self.assertNotIn("deliver", m2["attempts"])
        h = handoff.cold_handoff(self.wb, g2)
        self.assertEqual(self.wb.meta(g2)["status"], "needs_reconcile")
        self.assertNotIn("deliver", self.wb.meta(g2)["attempts"])

def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class HttpSse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="stage-e-http-")
        cls.port = free_port()
        cls.proc = subprocess.Popen([sys.executable, "-m", "stage_e.server", "--port", str(cls.port), "--workspace", cls.tmp],
                                    cwd=REPO, env={**os.environ, "PYTHONPATH": str(BACKEND)}, stdout=subprocess.PIPE, text=True)
        cls.proc.stdout.readline()
        cls.token = (Path(cls.tmp) / ".stage-e-token").read_text().strip()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def call(self, method, path, body=None, token=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Authorization": "Bearer " + (self.token if token is None else token),
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_http_flow_auth_sse_and_handoff(self):
        self.assertEqual(self.call("GET", "/api/stage-e/workspaces", token="wrong")[0], 403)
        self.assertEqual(self.call("GET", "/api/stage-e/workspaces", token="")[0], 403)
        self.assertEqual(self.call("GET", "/health")[1]["service"], "stage-e-workbench")
        events = []
        stop = threading.Event()

        def listen():
            req = urllib.request.Request(self.base + "/api/stage-e/events?token=" + self.token)
            with urllib.request.urlopen(req, timeout=60) as r:
                for line in r:
                    if line.startswith(b"event: change"):
                        events.append(line)
                    if stop.is_set():
                        break
        t = threading.Thread(target=listen, daemon=True)
        t.start()
        time.sleep(0.5)
        s, v = self.call("POST", "/api/stage-e/goals", {"text": GOAL})
        self.assertEqual(s, 200)
        gid = v["id"]
        self.assertEqual(v["status"], "awaiting_decision")
        self.assertEqual(v["declaration"]["protocol"], "stage-e.genui/1")
        s, lst = self.call("GET", "/api/stage-e/workspaces")
        self.assertEqual([w["id"] for w in lst["workspaces"]], [gid])
        self.assertEqual(self.call("POST", f"/api/stage-e/workspaces/{gid}/action", {"action": "pause"})[1]["paused"], True)
        self.assertEqual(self.call("POST", f"/api/stage-e/workspaces/{gid}/action", {"action": "resume"})[1]["paused"], False)
        s, v = self.call("POST", f"/api/stage-e/workspaces/{gid}/action", {"action": "approve", "decisionId": "d-decide"})
        self.assertEqual(v["status"], "completed")
        self.assertEqual(self.call("POST", f"/api/stage-e/workspaces/{gid}/action", {"action": "approve", "decisionId": "d-decide"})[0], 409)
        s, h = self.call("POST", f"/api/stage-e/workspaces/{gid}/handoff", {})
        self.assertEqual(h["handoff"]["drift"], [])
        self.assertEqual(h["handoff"]["rerunCompletedUnits"], [])
        s, rep = self.call("GET", f"/api/stage-e/workspaces/{gid}/verify")
        self.assertEqual(rep["verdict"], "PASS", rep.get("failing"))
        time.sleep(0.5)
        stop.set()
        self.assertGreater(len(events), 3, "SSE 应推送真实状态变化")
        print("\n[sse] change events:", len(events))


if __name__ == "__main__":
    unittest.main()
