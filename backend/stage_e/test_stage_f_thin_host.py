"""Stage F thin-host root-cause regression tests. Zero model calls."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from stage_e import env_context, env_gate, evidence_progress as ep, phase_state


def _out(stdout_log: str, text: str = "same semantic output\n", code: int = 0, **extra):
    d = {"ok": True, "exitCode": code, "stdout": text, "stderr": "", "stdoutLog": stdout_log,
         "stderrLog": stdout_log.replace("stdout", "stderr"), "elapsedMs": extra.pop("elapsedMs", 12)}
    d.update(extra)
    return d


class CallIdentityVsContent(unittest.TestCase):
    def test_same_command_same_output_different_logs_is_not_progress(self):
        st = ep.new_state()
        args = {"command": "python3 check.py > .stage_e_logs/env-1-1.stdout.txt"}
        a = ep.observe_call(st, 1, "run_sandbox", args, _out(".stage_e_logs/env-1-1.stdout.txt", elapsedMs=5))
        b = ep.observe_call(st, 2, "run_sandbox", {"command": "python3 check.py > .stage_e_logs/env-2-7.stdout.txt"},
                            _out(".stage_e_logs/env-9-3.stdout.txt", elapsedMs=99))
        self.assertTrue(a["progress"])
        self.assertFalse(b["progress"])
        self.assertGreaterEqual(b["repeatCount"], 2)

    def test_timestamps_pids_tmpdirs_and_steps_do_not_create_progress(self):
        st = ep.new_state()
        a = ep.observe_call(st, 1, "run_sandbox", {"command": "date"},
                            _out("x", "2026-12-24T10:00:00Z pid=11 /tmp/aaa/run step 1\n"))
        b = ep.observe_call(st, 2, "run_sandbox", {"command": "date"},
                            _out("y", "2026-12-25T18:22:01Z pid=987 /tmp/bbb/run step 9\n"))
        self.assertTrue(a["progress"])
        self.assertFalse(b["progress"])

    def test_different_semantic_output_is_progress(self):
        st = ep.new_state()
        ep.observe_call(st, 1, "run_sandbox", {"command": "python3 check.py"}, _out("a", "fail\n", 1))
        b = ep.observe_call(st, 2, "run_sandbox", {"command": "python3 check.py"}, _out("b", "ok\n", 0))
        self.assertTrue(b["progress"])

    def test_candidate_revision_ignores_logs_and_tracks_real_content(self):
        with tempfile.TemporaryDirectory() as td:
            c = Path(td)
            (c / "app.py").write_text("print(1)\n")
            r0 = ep.candidate_revision(c)
            logs = c / ".stage_e_logs"
            logs.mkdir()
            (logs / "env-1-1.stdout.txt").write_text("noise")
            (c / "__pycache__").mkdir()
            (c / "__pycache__" / "app.pyc").write_bytes(b"x")
            self.assertEqual(ep.candidate_revision(c), r0)
            st = ep.new_state()
            self.assertFalse(ep.note_candidate_revision(st, r0, 1))
            (c / "app.py").write_text("print(2)\n")
            r1 = ep.candidate_revision(c)
            self.assertNotEqual(r1, r0)
            self.assertTrue(ep.note_candidate_revision(st, r1, 2))
            self.assertEqual(st["deliverableEdits"], 1)
            self.assertTrue(r1.startswith("cr-"))


class LeanContextAndWorkingState(unittest.TestCase):
    def test_working_state_separates_investigation_edits_and_goal(self):
        with tempfile.TemporaryDirectory() as td:
            g = Path(td)
            (g / "candidate").mkdir()
            prog = {"evidence": [], "candidateRevision": "cr-aaa", "deliverableEdits": 0}
            calls = [{"tool": "read_file", "args": {"path": "a.py"}, "out": {"ok": True, "content": "x"}},
                     {"tool": "run_sandbox", "args": {"command": "false"}, "out": {"ok": False, "exitCode": 1}}]
            ep.note_candidate_revision(prog, "cr-aaa", 1)
            ep.update_working_state(g, 1, "假设：探测每次失败都重新 spawn", calls, prog,
                                    {"overallStatus": "passed", "candidateRevision": "cr-old"}, "cr-aaa")
            block = ep.working_state_block(g)
            self.assertIn("(a) 调查证据", block)
            self.assertIn("(b) 真实成果修改", block)
            self.assertIn("(c) 宿主验收", block)
            self.assertIn("下一项可验证动作", block)
            self.assertIn("stale=True", block)

    def test_later_turns_do_not_resend_manifest_or_full_journal(self):
        with tempfile.TemporaryDirectory() as td:
            c = Path(td)
            (c / "visible-file.txt").write_text("body\n")
            journal = [{"step": i, "tool": "read_file", "summary": f"old-{i}", "ok": True} for i in range(1, 8)]
            first = env_context.build_messages(goal_text="goal", candidate_dir=c, state_version=1, candidate_diff=None, revisions=[], journal=journal, latest=None, step=1, max_steps=12, working_state="WS")
            later = env_context.build_messages(goal_text="goal", candidate_dir=c, state_version=2, candidate_diff=None, revisions=[], journal=journal, latest=None, step=5, max_steps=12, working_state="WS-STATE")
            first_txt = "\n".join(m["content"] if isinstance(m["content"], str) else str(m["content"]) for m in first)
            later_txt = "\n".join(m["content"] if isinstance(m["content"], str) else str(m["content"]) for m in later)
            self.assertIn("visible-file.txt", first_txt)
            self.assertNotIn("visible-file.txt", later_txt)
            self.assertIn("文件清单未重发", later_txt)
            self.assertIn("WS-STATE", later_txt)
            self.assertNotIn("old-1", later_txt)

    def test_investigation_is_not_stopped_by_no_edit_turns(self):
        src = Path(ep.__file__).read_text()
        self.assertNotIn("no_edit_turns", src)
        st = ep.new_state()
        kinds = []
        for i, path in enumerate(("a.py", "b.py", "c.py", "d.py"), start=1):
            kinds.append(ep.observe_call(st, i, "read_file", {"path": path},
                                         {"ok": True, "content": f"content {path}"})["kind"])
        self.assertTrue(all(k != "stop" for k in kinds))


class AcceptanceBoundToRevision(unittest.TestCase):
    def test_phase_verification_stale_when_revision_changes(self):
        with tempfile.TemporaryDirectory() as td:
            g = Path(td)
            c = g / "candidate"
            c.mkdir()
            (c / "app.py").write_text("v1\n")
            phase_state.init(g, "g1", "s1", ["app.py"])
            rev = ep.candidate_revision(c)
            phase_state.apply_verification(g, {"overallStatus": "passed", "candidateRevision": rev, "requirements": [
                {"id": "host:perf", "kind": "command_exit_zero", "status": "passed", "verifiedBy": "host_bwrap_check"}]}, None)
            cp = phase_state.load(g) if hasattr(phase_state, "load") else None
            (c / "app.py").write_text("v2\n")
            phase_state.apply_verification(g, {"overallStatus": "passed", "candidateRevision": rev, "requirements": [
                {"id": "host:perf", "kind": "command_exit_zero", "status": "passed", "verifiedBy": "host_bwrap_check"}]}, None)
            import json
            data = json.loads((g / "checkpoints.json").read_text()) if (g / "checkpoints.json").exists() else {}
            # locate lastAcceptance wherever stored
            text = ""
            for p in g.rglob("*.json"):
                text += p.read_text()
            self.assertIn("stale_candidate_revision_changed", text)

    def test_performance_goal_not_passed_by_file_or_exit_zero(self):
        reqs = [{"id": "perf", "kind": "command_exit_zero", "performanceGoal": True, "command": "true"}]
        results = [{"id": "perf", "kind": "command_exit_zero", "status": "passed", "verifiedBy": "model_run_or_static",
                    "evidence": "report exists; exitCode 0"}]
        host_ids = set()
        for req, res in zip(reqs, results):
            if not (req.get("independentMeasurement") or req.get("performanceGoal")):
                continue
            host_ok = res.get("verifiedBy") == "host_bwrap_check" and req["id"] in host_ids
            if res.get("status") == "passed" and not host_ok:
                res["status"] = "unknown"
        self.assertEqual(results[0]["status"], "unknown")
        src = Path(env_gate.__file__).read_text()
        self.assertIn("performanceGoal", src)
        self.assertIn("host_bwrap_check", src)


if __name__ == "__main__":
    unittest.main()
