"""Stage F · 基础能力确定性测试（协议桩，不调用真实模型）。

覆盖：阶段切换与跨会话/跨进程检查点接手、证据感知进展（调查算进展；完全相同的空转触发止损）、
按需动态 spawn_helper、API 契约字段（决定的人话字段只透传不编造、SSE delta、阶段检查点视图）。
"""
from __future__ import annotations

import http.client
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from stage_e import evidence_progress, phase_state
from stage_e.orchestrator import Workbench
from stage_e.test_round6_environment import ToolStubServer

REPO = Path(__file__).resolve().parents[2]


def reply(calls=None, text=""):
    msg = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = calls
    return msg


def tc(name, args, i=0):
    return {"id": f"call-{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class Stub:
    def __init__(self, steps):
        self.steps = steps
        self.srv = ToolStubServer(self.handle)
        self.port = self.srv.port if hasattr(self.srv, "port") else None

    def handle(self, body, idx):
        return self.steps[min(idx, len(self.steps) - 1)](body, idx) if callable(self.steps[min(idx, len(self.steps) - 1)]) \
            else self.steps[min(idx, len(self.steps) - 1)]

    def __enter__(self):
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.srv.close()


def stub_port(srv) -> int:
    return srv.server_address[1]


class PhaseCheckpointUnit(unittest.TestCase):
    def test_dynamic_names_branching_parallel_and_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            g = Path(d)
            (g / "candidate").mkdir()
            (g / "candidate" / "audit.md").write_text("root cause")
            cp0 = phase_state.init(g, "g1", "s1", ["audit.md", "patch"])
            self.assertEqual(cp0["nodes"], {})  # 宿主不预置任何阶段
            src = Path(phase_state.__file__).read_text(encoding="utf-8")
            for fixed in ("investigate", "implement", "handoff", "PHASES"):
                self.assertNotIn(fixed, src)
            T = phase_state.apply_tool
            self.assertTrue(T(g, "s1", {"action": "declare", "phase": "摸底-基线测量"})["ok"])
            self.assertFalse(T(g, "s1", {"action": "declare", "phase": "x", "depends_on": ["未声明"]})["ok"])
            # 分支：两个并行分支依赖同一自定义节点
            self.assertTrue(T(g, "s1", {"action": "declare", "phase": "branch/log-fix", "depends_on": ["摸底-基线测量"],
                                        "branch": "logs"})["ok"])
            self.assertTrue(T(g, "s1", {"action": "declare", "phase": "branch/spawn-fix", "depends_on": ["摸底-基线测量"],
                                        "branch": "spawns"})["ok"])
            T(g, "s1", {"action": "activate", "phase": "branch/log-fix"})
            T(g, "s1", {"action": "activate", "phase": "branch/spawn-fix"})
            cp = phase_state.load(g)
            self.assertEqual(phase_state.active_nodes(cp), ["branch/log-fix", "branch/spawn-fix"])
            # 非线性：先记录后声明的依赖节点也可以，之后重新打开
            rec = T(g, "s1", {"action": "record", "phase": "branch/log-fix", "evidence_refs": ["audit.md"]})
            self.assertTrue(rec["ok"])
            self.assertEqual(rec["verification"], "unverified")
            T(g, "s1", {"action": "record", "phase": "摸底-基线测量", "evidence_refs": ["audit.md"]})
            ro = T(g, "s1", {"action": "reopen", "phase": "branch/log-fix", "note": "发现新证据"})
            self.assertEqual(ro["reopenCount"], 1)
            cp = phase_state.load(g)
            self.assertEqual(cp["nodes"]["branch/log-fix"]["recordStatus"], "reopened")
            self.assertEqual(cp["nodes"]["branch/log-fix"]["dependsOn"], ["摸底-基线测量"])
            phase_state.touch_step(g, "s1", 4, 2)
            ptr = phase_state.note_session(g, "s2", "resumed")
            self.assertEqual(ptr["step"], 4)
            self.assertIsNone(phase_state.note_session(g, "s2", "resumed"))
            self.assertIn("branch/spawn-fix", phase_state.prompt_block(g))

    def test_evidence_file_existence_is_not_verification(self):
        with tempfile.TemporaryDirectory() as d:
            g = Path(d)
            (g / "candidate").mkdir()
            (g / "candidate" / "report.json").write_text("{}")
            phase_state.init(g, "g1", "s1", ["report.json"])
            T = phase_state.apply_tool
            T(g, "s1", {"action": "declare", "phase": "自定义阶段"})
            T(g, "s1", {"action": "record", "phase": "自定义阶段", "evidence_refs": ["report.json"]})
            # 模型不能通过工具把成果标为 verified
            T(g, "s1", {"action": "deliverable", "deliverable": "report.json", "status": "verified"})
            cp = phase_state.load(g)
            self.assertTrue(cp["deliverables"]["report.json"]["evidence"][-1]["exists"])
            self.assertEqual(cp["deliverables"]["report.json"]["recordStatus"], "recorded")
            self.assertEqual(cp["deliverables"]["report.json"]["verification"]["status"], "unverified")
            self.assertEqual(cp["nodes"]["自定义阶段"]["verification"]["status"], "unverified")
            # 只有文件存在类检查通过，也不算验证
            phase_state.apply_verification(g, {"overallStatus": "passed", "requirements": [
                {"id": "deliverable:report.json", "kind": "file_exists", "status": "passed"}]})
            self.assertEqual(phase_state.load(g)["deliverables"]["report.json"]["verification"]["status"], "unverified")
            # 真实验收命令失败 -> failed；通过 -> verified
            phase_state.apply_verification(g, {"overallStatus": "failed", "requirements": [
                {"id": "check-report.json", "kind": "command_exit_zero", "status": "failed"}]})
            self.assertEqual(phase_state.load(g)["deliverables"]["report.json"]["verification"]["status"], "failed")
            phase_state.apply_verification(g, {"overallStatus": "passed", "requirements": [
                {"id": "check-report.json", "kind": "command_exit_zero", "status": "passed"}]})
            self.assertEqual(phase_state.load(g)["deliverables"]["report.json"]["verification"]["status"], "verified")


class EvidenceProgressUnit(unittest.TestCase):
    def test_investigation_counts_as_progress_and_spin_stops(self):
        st = evidence_progress.new_state()
        for i, path in enumerate(["a.py", "b.py", "c.py", "d.py"]):
            r = evidence_progress.observe_call(st, i + 1, "read_file", {"path": path}, {"ok": True, "content": path})
            self.assertTrue(r["progress"], path)
        r = evidence_progress.observe_call(st, 5, "run_sandbox", {"command": "pytest -q"}, {"ok": False, "exitCode": 1})
        self.assertTrue(r["progress"])
        self.assertFalse(evidence_progress.stuck(st)["stop_loss"])
        for i in range(3):
            evidence_progress.observe_call(st, 6 + i, "read_file", {"path": "a.py"}, {"ok": True, "content": "a.py"})
        self.assertTrue(evidence_progress.stuck(st)["stop_loss"])
        self.assertEqual(evidence_progress.station_mode(st)["mode"], "single_strong_model")

    def test_same_read_with_new_content_is_new_evidence(self):
        st = evidence_progress.new_state()
        for i in range(4):
            evidence_progress.observe_call(st, i, "read_file", {"path": "log.txt"}, {"ok": True, "content": f"v{i}"})
        self.assertFalse(evidence_progress.stuck(st)["stop_loss"])

    def test_dynamic_helper(self):
        st = evidence_progress.new_state()
        evidence_progress.observe_call(st, 1, "spawn_helper", {"role": "verifier"}, {"ok": True, "response": "looks fine"})
        self.assertEqual(evidence_progress.station_mode(st)["mode"], "multi_station_on_demand")
        self.assertFalse(evidence_progress.station_mode(st)["mandatory"])


class LoopIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old = {k: os.environ.get(k) for k in ("STAGE_E_MODEL_ROUTE_FILE", "STAGE_F_PHASE_CHECKPOINT",
                                                   "STAGE_F_PHASE_DELIVERABLES", "STAGE_F_PAUSE_AT_CHECKPOINT")}

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def route(self, port):
        rf = self.root / "route.json"
        rf.write_text(json.dumps({"sources": [{"id": "stub", "adapter": "openai-compatible",
                                               "baseUrl": f"http://127.0.0.1:{port}/v1", "model": "stub-model",
                                               "funding": "free", "protocolTestHarness": True, "maxTokens": 2048}]}))
        os.environ["STAGE_E_MODEL_ROUTE_FILE"] = str(rf)

    def test_investigation_only_turns_are_not_killed(self):
        steps = [reply([tc("list_files", {})]), reply([tc("read_file", {"path": "data.txt"})]),
                 reply([tc("read_file", {"path": "data.txt", "offset": 2, "limit": 1})]),
                 reply([tc("write_file", {"path": "out.txt", "content": "done\n"})]),
                 reply([tc("finish", {"summary": "ok", "deliverables": ["out.txt"]})])]
        srv = ToolStubServer(lambda idx, body: steps[min(idx, len(steps) - 1)])
        try:
            self.route(srv.port)
            wb = Workbench(self.root / "ws")
            v = wb.submit("调查 data.txt 并写出 out.txt", execution_mode="environment",
                          seed_files={"data.txt": "a\nb\nc\n"}, max_steps=8)
            m = wb.meta(v["id"])
            self.assertNotEqual((m.get("stopLoss") or {}).get("trigger"), "evidence_progress")
            self.assertGreaterEqual(m["evidenceProgress"]["progressKinds"].get("investigation_read", 0), 2)
            self.assertEqual(m["stationMode"]["mode"], "single_strong_model")
        finally:
            srv.close()

    def test_identical_spin_triggers_stop_loss(self):
        steps = [reply([tc("read_file", {"path": "data.txt"})])] * 8
        srv = ToolStubServer(lambda idx, body: steps[0])
        try:
            self.route(srv.port)
            wb = Workbench(self.root / "ws")
            v = wb.submit("读取 data.txt", execution_mode="environment", seed_files={"data.txt": "a\n"}, max_steps=8)
            m = wb.meta(v["id"])
            self.assertEqual(m["status"], "blocked")
            self.assertEqual(len(m["envSteps"]), 3)
            self.assertIn("identical_tool_call_repeated", json.dumps(m.get("stopLoss")))
        finally:
            srv.close()

    def test_phase_boundary_pause_then_new_process_resume(self):
        s1 = [reply([tc("read_file", {"path": "data.txt"}),
                     tc("write_file", {"path": "audit.md", "content": "# audit\nfound\n"}, 1)]),
              reply([tc("checkpoint_phase", {"action": "declare", "phase": "基线摸底"}),
                     tc("checkpoint_phase", {"action": "record", "phase": "基线摸底", "evidence_refs": ["audit.md"]}, 1)])]
        srv = ToolStubServer(lambda idx, body: s1[min(idx, len(s1) - 1)])
        ws = self.root / "ws"
        try:
            self.route(srv.port)
            os.environ["STAGE_F_PHASE_CHECKPOINT"] = "1"
            os.environ["STAGE_F_PHASE_DELIVERABLES"] = "audit.md,out.txt"
            os.environ["STAGE_F_PAUSE_AT_CHECKPOINT"] = "1"
            wb = Workbench(ws)
            v = wb.submit("长目标：调查并交付 audit.md 与 out.txt", execution_mode="environment",
                          seed_files={"data.txt": "a\n"}, max_steps=8)
            gid = v["id"]
            m = wb.meta(gid)
            self.assertEqual(m["status"], "paused")
            cp = phase_state.load(wb.gdir(gid))
            self.assertEqual(cp["nodes"]["基线摸底"]["recordStatus"], "recorded")
            self.assertEqual(cp["nodes"]["基线摸底"]["verification"]["status"], "unverified")
            steps_before = len(m["envSteps"])
        finally:
            srv.close()
        # 全新 OS 进程接手：只读磁盘状态
        s2 = [reply([tc("write_file", {"path": "out.txt", "content": "fixed\n"}),
                     tc("checkpoint_phase", {"action": "declare", "phase": "并行修复-B", "depends_on": ["基线摸底"]}, 1)]),
              reply([tc("checkpoint_phase", {"action": "record", "phase": "并行修复-B", "evidence_refs": ["out.txt"]}),
                     tc("checkpoint_phase", {"action": "deliverable", "deliverable": "out.txt"}, 1)]),
              reply([tc("finish", {"summary": "done", "deliverables": ["audit.md", "out.txt"]})])]
        srv2 = ToolStubServer(lambda idx, body: s2[min(idx, len(s2) - 1)])
        try:
            self.route(srv2.port)
            os.environ.pop("STAGE_F_PAUSE_AT_CHECKPOINT", None)
            code = ("import sys, json; sys.path.insert(0, %r); from stage_e.orchestrator import Workbench; "
                    "wb = Workbench(%r); from stage_e.env_loop import resume_environment_goal; "
                    "resume_environment_goal(wb, %r); print(json.dumps({'session': wb.session}))") % (
                        str(REPO / "backend"), str(ws), gid)
            p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                               cwd=str(REPO), env=dict(os.environ, PYTHONPATH=str(REPO / "backend")))
            self.assertEqual(p.returncode, 0, p.stderr)
            wb2 = Workbench(ws)
            m2 = wb2.meta(gid)
            cp2 = phase_state.load(wb2.gdir(gid))
            self.assertEqual(cp2["nodes"]["并行修复-B"]["recordStatus"], "recorded")
            self.assertEqual(cp2["nodes"]["并行修复-B"]["dependsOn"], ["基线摸底"])
            self.assertEqual(cp2["nodes"]["基线摸底"]["recordStatus"], "recorded")
            resumed = [s for s in cp2["sessions"] if s["event"] == "resumed"]
            self.assertEqual(len(resumed), 1)
            self.assertEqual(resumed[0]["recordedNodesAtResume"], ["基线摸底"])
            self.assertGreaterEqual(len(m2["envSteps"]), steps_before)
            first_prompt = json.dumps(srv2.calls[0], ensure_ascii=False)
            self.assertIn("基线摸底: 记录状态=recorded", first_prompt)
            view = wb2.view(gid)
            self.assertEqual(view["phaseCheckpoint"]["nodeOrder"], cp2["nodeOrder"])
            self.assertEqual(view["phaseCheckpoint"]["contract"], "stage-f.dynamic-checkpoint-graph/2")
        finally:
            srv2.close()


class ApiContract(unittest.TestCase):
    def test_decision_plain_fields_passthrough_only_when_present(self):
        with tempfile.TemporaryDirectory() as d:
            wb = Workbench(Path(d) / "ws")
            v = wb.submit("整理清单", proposal=None, execution_mode="task_graph")
            gid = v["id"]
            m = wb.meta(gid)
            m["decisions"]["d-1"] = {"id": "d-1", "unitId": "u", "type": "approval", "prompt": "是否继续",
                                     "state": "pending", "answer": None}
            m["decisions"]["d-2"] = {"id": "d-2", "unitId": "v", "type": "approval", "prompt": "是否发布",
                                     "state": "pending", "answer": None, "recommendation": "建议先在候选区验证",
                                     "reason": "尚未独立验收", "consequence": "同意后才会提交"}
            wb.save(m)
            ds = {x["id"]: x for x in wb.view(gid)["decisions"]}
            self.assertNotIn("recommendation", ds["d-1"])
            self.assertEqual(ds["d-2"]["consequence"], "同意后才会提交")
            self.assertIn("stateVersion", wb.view(gid))

    def test_events_carry_delta(self):
        with tempfile.TemporaryDirectory() as d:
            wb = Workbench(Path(d) / "ws")
            got = []
            wb.listeners.append(got.append)
            v = wb.submit("整理清单", execution_mode="task_graph")
            wb.event(v["id"], "decision_requested", decisionId="d-1")
            rec = got[-1]
            self.assertEqual(rec["kind"], "decision_requested")
            self.assertEqual(rec["delta"]["goalId"], v["id"])
            self.assertIn("decisions", rec["delta"]["changedDomains"])
            self.assertIn("stateVersion", rec["delta"])


if __name__ == "__main__":
    unittest.main()
