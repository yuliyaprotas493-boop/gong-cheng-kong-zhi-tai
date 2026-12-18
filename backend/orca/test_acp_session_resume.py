import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import model_resources as mr
from acp_conversation_store import Conversation, StoreError

HERE = Path(__file__).resolve().parent


def source_record():
    return {"id": "oc", "adapter": "opencode", "platform": "OpenCode", "quotaPool": "pool",
            "funding": "free", "models": [{"id": "oc/model", "effortOrder": ["low", "mid", "high"],
            "capabilities": ["text"]}]}


def source_binding(model="oc/model", minimum="low"):
    return {"sourceId": "oc", "platform": "OpenCode", "model": model,
            "minEffort": minimum, "maxEffort": "high"}


class ResumeProvider:
    """ACP provider double with state persisted outside each client/process."""
    def __init__(self, source, state_path):
        self.source, self.state_path = source, Path(state_path)
        self.calls = []
        self.text_parts = []
        self.updates = []
        self.permission_requests = 0
        self.config_violation = False
        self.config_guard = None
        self.closed = False
        self.model = "default"
        self.effort = "low"

    def _read(self):
        return json.loads(self.state_path.read_text())

    def _write(self, state):
        self.state_path.write_text(json.dumps(state))

    def _options(self):
        model_id = next(iter(self.source["models"]))
        return [
            {"id": "selected_model", "category": "model", "type": "select", "currentValue": self.model,
             "options": [{"value": value} for value in ["default", model_id]]},
            {"id": "reasoning_effort", "category": "thought_level", "type": "select", "currentValue": self.effort,
             "options": [{"value": value} for value in ["low", "mid", "high"]]},
        ]

    def call(self, method, params, timeout):
        self.calls.append((method, params))
        if method == "initialize":
            state = self._read()
            result = {"protocolVersion": 1}
            if state.get("resumeCapability", True):
                result["agentCapabilities"] = {"sessionCapabilities": {"resume": {}}}
            return {"result": result}
        if method == "session/new":
            state = self._read()
            state["next"] += 1
            session_id = "provider-session-" + str(state["next"])
            state["sessions"][session_id] = {"cwd": params["cwd"], "prompts": [], "resumes": 0}
            self._write(state)
            return {"result": {"sessionId": session_id, "configOptions": self._options()}}
        if method == "session/resume":
            state = self._read()
            session = state["sessions"].get(params["sessionId"])
            if session is None:
                return {"error": {"code": -32004, "message": "unknown session"}}
            session["resumes"] += 1
            session["resumeCwd"] = params["cwd"]
            self._write(state)
            return {"result": {"sessionId": params["sessionId"], "configOptions": self._options()}}
        if method == "session/set_config_option":
            if params["configId"] == "selected_model":
                self.model = params["value"]
            else:
                self.effort = params["value"]
            return {"result": {"configOptions": self._options()}}
        if method == "session/prompt":
            state = self._read()
            session = state["sessions"].get(params["sessionId"])
            if session is None:
                return {"error": {"code": -32004, "message": "unknown session"}}
            session["prompts"].append([item["text"] for item in params["prompt"] if item.get("type") == "text"])
            self._write(state)
            self.text_parts = ["reply"]
            return {"result": {"stopReason": "end_turn"}}
        raise AssertionError(method)

    def close(self):
        self.closed = True


def _child_run(root, state_path, invocation, conversation_id="mobile-thread", seat="bing.1",
               minimum="low", use_conversation=True):
    script = r'''import json, sys
from pathlib import Path
from test_acp_session_resume import source_record, source_binding, ResumeProvider
import model_resources as mr
root, state_path, invocation, alias, seat, minimum, use_conversation = sys.argv[1:]
source = source_record()
index = mr.source_index({"version": 1, "sources": [source]})
binding = source_binding(minimum=minimum)
def factory(source, cwd):
    return ResumeProvider(source, state_path)
kwargs = {"conversation_id": alias} if use_conversation == "1" else {}
receipt = mr.run_bound(Path(root), index, [binding], invocation, "prompt-" + invocation,
    seat=seat, action="research", factory=factory, **kwargs)
print(json.dumps({"state": receipt["state"], "waitingReason": receipt.get("waitingReason")}))
'''
    proc = subprocess.run([sys.executable, "-c", script, str(root), str(state_path), invocation,
                           conversation_id, seat, minimum, "1" if use_conversation else "0"],
                          cwd=HERE, text=True, capture_output=True)
    if proc.returncode not in (0, 1):
        raise AssertionError(proc.stderr or proc.stdout)
    return json.loads(proc.stdout.strip().splitlines()[-1])


class SessionResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state_path = self.root / "provider-state.json"
        self.state_path.write_text(json.dumps({"next": 0, "sessions": {}, "resumeCapability": True}))

    def provider_state(self):
        return json.loads(self.state_path.read_text())

    def mapping_files(self):
        directory = self.root / "acp-conversations"
        return list(directory.glob("*.json")) if directory.exists() else []

    def test_session_resumes_across_separate_processes_without_replaying_history(self):
        first = _child_run(self.root, self.state_path, "first")
        second = _child_run(self.root, self.state_path, "second")
        self.assertEqual(first["state"], "completed")
        self.assertEqual(second["state"], "completed")
        state = self.provider_state()
        self.assertEqual(len(state["sessions"]), 1)
        session = next(iter(state["sessions"].values()))
        self.assertEqual(session["prompts"], [["prompt-first"], ["prompt-second"]])
        self.assertEqual(session["resumes"], 1)
        self.assertEqual(session["resumeCwd"], session["cwd"])
        self.assertEqual(len(self.mapping_files()), 1)
        saved = self.mapping_files()[0]
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("prompt-first", saved.read_text())
        self.assertNotIn("prompt-second", saved.read_text())
        self.assertEqual((self.root / "acp-conversations").stat().st_mode & 0o777, 0o700)

    def test_provider_without_resume_capability_fails_closed(self):
        state = self.provider_state()
        state["resumeCapability"] = False
        self.state_path.write_text(json.dumps(state))
        result = _child_run(self.root, self.state_path, "unsupported")
        self.assertEqual(result["state"], "resource_waiting")
        self.assertEqual(result["waitingReason"], "session_resume_unsupported")
        self.assertEqual(self.provider_state()["sessions"], {})

    def test_unknown_provider_session_fails_closed_without_new_session(self):
        self.assertEqual(_child_run(self.root, self.state_path, "first")["state"], "completed")
        mapping = self.mapping_files()[0]
        record = json.loads(mapping.read_text())
        record["sessionId"] = "provider-session-missing"
        mapping.write_text(json.dumps(record))
        result = _child_run(self.root, self.state_path, "second")
        self.assertEqual(result["state"], "resource_waiting")
        self.assertEqual(result["waitingReason"], "session/resume")
        state = self.provider_state()
        self.assertEqual(len(state["sessions"]), 1)
        self.assertEqual(next(iter(state["sessions"].values()))["prompts"], [["prompt-first"]])

    def test_changed_binding_fails_closed_before_connecting_provider(self):
        self.assertEqual(_child_run(self.root, self.state_path, "first")["state"], "completed")
        result = _child_run(self.root, self.state_path, "second", minimum="mid")
        self.assertEqual(result["state"], "resource_waiting")
        self.assertEqual(result["waitingReason"], "conversation_binding_changed")
        self.assertEqual(next(iter(self.provider_state()["sessions"].values()))["prompts"], [["prompt-first"]])

    def test_corrupt_mapping_blocks_provider_call(self):
        _child_run(self.root, self.state_path, "first")
        self.mapping_files()[0].write_text("{")
        result = _child_run(self.root, self.state_path, "second")
        self.assertEqual(result["state"], "resource_waiting")
        self.assertEqual(result["waitingReason"], "conversation_state_invalid")
        self.assertEqual(next(iter(self.provider_state()["sessions"].values()))["prompts"], [["prompt-first"]])

    def test_seat_and_action_are_separate_conversation_scopes(self):
        first = Conversation(self.root, "alias", "bing.1", "research", None,
                             "oc", source_binding())
        with first as session:
            session.persist("sid-one")
            cwd_one = session.cwd
        second = Conversation(self.root, "alias", "bing.2", "research", None,
                              "oc", source_binding())
        with second as session:
            self.assertIsNone(session.session_id)
            session.persist("sid-two")
            cwd_two = session.cwd
        third = Conversation(self.root, "alias", "bing.1", "plan", None,
                             "oc", source_binding())
        with third as session:
            self.assertIsNone(session.session_id)
            session.persist("sid-three")
            cwd_three = session.cwd
        self.assertEqual(len({cwd_one, cwd_two, cwd_three}), 3)
        self.assertEqual(len(self.mapping_files()), 3)

    def test_changed_source_or_multiple_routes_rejected(self):
        index = mr.source_index({"version": 1, "sources": [source_record()]})
        with self.assertRaises(ValueError):
            mr.run_bound(self.root, index, [source_binding(), source_binding()], "bad", "task",
                         seat="bing.1", action="research", factory=lambda *_: None,
                         conversation_id="alias")

    def test_binding_mismatch_and_lock_contention_are_fail_closed(self):
        with Conversation(self.root, "locked", "bing.1", "research", None,
                          "oc", source_binding()) as first:
            first.persist("sid-one")
            second = Conversation(self.root, "locked", "bing.1", "research", None,
                                  "oc", source_binding())
            with self.assertRaises(StoreError) as busy:
                second.__enter__()
            self.assertEqual(busy.exception.stage, "conversation_busy")
        changed = Conversation(self.root, "locked", "bing.1", "research", None,
                               "oc", source_binding(minimum="mid"))
        with self.assertRaises(StoreError) as mismatch:
            changed.__enter__()
        self.assertEqual(mismatch.exception.stage, "conversation_binding_changed")

    def test_group_or_world_writable_data_root_is_rejected(self):
        unsafe_root = self.root / "unsafe-root"
        unsafe_root.mkdir(mode=0o700)
        unsafe_root.chmod(0o777)
        session = Conversation(unsafe_root, "alias", "bing.1", "research", None,
                               "oc", source_binding())
        with self.assertRaises(StoreError) as unsafe:
            session.__enter__()
        self.assertEqual(unsafe.exception.stage, "conversation_storage_unsafe")

    def test_symlinked_data_root_is_rejected_before_writing_to_target(self):
        target = self.root / "private-target"
        target.mkdir(mode=0o700)
        alias = self.root / "root-link"
        alias.symlink_to(target, target_is_directory=True)
        session = Conversation(alias, "alias", "bing.1", "research", None,
                               "oc", source_binding())
        with self.assertRaises(StoreError) as unsafe:
            session.__enter__()
        self.assertEqual(unsafe.exception.stage, "conversation_storage_unsafe")
        self.assertFalse((target / "acp-conversations").exists())

    def test_symlinked_data_root_ancestor_is_rejected_before_directory_creation(self):
        target_parent = self.root / "private-parent"
        target_parent.mkdir(mode=0o700)
        alias_parent = self.root / "parent-link"
        alias_parent.symlink_to(target_parent, target_is_directory=True)
        session = Conversation(alias_parent / "data", "alias", "bing.1", "research", None,
                               "oc", source_binding())
        with self.assertRaises(StoreError) as unsafe:
            session.__enter__()
        self.assertEqual(unsafe.exception.stage, "conversation_storage_unsafe")
        self.assertFalse((target_parent / "data").exists())

    def test_default_calls_keep_fresh_sessions_without_resume(self):
        _child_run(self.root, self.state_path, "ordinary-one", use_conversation=False)
        _child_run(self.root, self.state_path, "ordinary-two", use_conversation=False)
        state = self.provider_state()
        self.assertEqual(len(state["sessions"]), 2)
        self.assertTrue(all(not session["resumes"] for session in state["sessions"].values()))
        self.assertEqual(self.mapping_files(), [])


if __name__ == "__main__":
    unittest.main()
