import copy
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import goal_planner as gp
import goal_runner as gr
import model_resources as mr
import resource_config as cfg
from channel_tasks import ChannelTasks, BlockedError
from test_model_resources import Fake, policy, binding


class GoalPlannerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "tasks.json"
        ChannelTasks(self.db).create_channel("work", "muse.1", instructions="current brief", members=["bing.1", "li_ritual.1"], channel_id="work")
        self.envelope = {"requestId": "request1", "authorizationRef": "local-test", "originalInput": "  原始目标\n  ",
                         "objective": "research", "boundaries": "read-only text", "acceptance": "evidence",
                         "expiresAt": time.time()+3600, "maxDispatches": 5, "retryDelaySec": 30}
        self.steps = [{"key": "a", "seat": "bing.1", "action": "research", "instruction": "A", "effort": "max", "dependsOn": []},
                      {"key": "b", "seat": "li_ritual.1", "action": "document", "instruction": "B", "effort": "min", "dependsOn": ["a"]}]
        self.output = json.dumps({"steps": self.steps})
        self.clients = []
        self.behavior = {}
        self.hook = None
        sources = {"version": 1, "sources": [policy("oc", "opencode", "pool", "oc/model")]}
        rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=sources)
        for seat in ("muse.1", "bing.1", "li_ritual.1"):
            rev = cfg.change(self.root, mr, rev, seat=seat, bindings=[binding("oc", "opencode", "oc/model")])

    def factory(self, source, cwd):
        client = Fake(source, self.behavior)
        self.clients.append(client)
        original = client.call
        def call(method, params, timeout):
            if self.hook:
                self.hook(method)
            reply = original(method, params, timeout)
            if method == "session/prompt":
                client.text_parts = [self.output]
            return reply
        client.call = call
        return client

    def plan(self, **kw):
        return gp.plan(self.db, self.root, "work", self.envelope, factory=self.factory, **kw)

    def prompts(self):
        return [json.loads(p["prompt"][0]["text"]) for c in self.clients for m, p in c.calls if m == "session/prompt"]

    def apply(self, digest):
        return gp.apply(self.db, self.root, self.envelope["requestId"], digest)

    def test_model_plan_is_proposal_not_execution(self):
        r = self.plan()
        self.assertEqual(r["state"], "proposal_ready")
        self.assertEqual(r["contract"], {**self.envelope, "steps": self.steps})
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])
        self.assertEqual(self.prompts()[0]["authorization"], self.envelope)
        self.assertEqual(self.plan(), r)
        self.assertEqual(len(self.prompts()), 1)
        with self.assertRaises(BlockedError):
            self.apply("wrong digest")
        goal = self.apply(r["proposalDigest"])
        self.assertEqual(goal["phase"], "ready")
        self.assertEqual(len(ChannelTasks(self.db).list_tasks()), 3)
        self.assertEqual(self.apply(r["proposalDigest"]), goal)
        self.assertEqual(len(self.prompts()), 1)
        with self.assertRaises(BlockedError):
            self.plan()

    def test_model_cannot_expand_authorization(self):
        self.output = json.dumps({"steps": self.steps, "maxDispatches": 1000})
        self.assertEqual(self.plan()["state"], "invalid_proposal")
        self.assertEqual(self.plan()["state"], "invalid_proposal")
        with self.assertRaises(BlockedError):
            self.apply("any")
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])

    def test_invalid_plan_variants(self):
        record = {"envelope": self.envelope, "eligible": {"bing.1": ["research"], "li_ritual.1": ["document"]}}
        for k, v in (("action", "deploy"), ("seat", "bing.2"), ("effort", "ultra"), ("dependsOn", ["b"])):
            steps = copy.deepcopy(self.steps)
            steps[0][k] = v
            with self.assertRaises(ValueError):
                gp.parse_plan(json.dumps({"steps": steps}), record)
        for raw in ('{"steps":[],"steps":[]}', 'not json', '[]', 'x' * 262145):
            with self.assertRaises(ValueError):
                gp.parse_plan(raw, record)

    def test_expired_or_malformed_authorization_no_call(self):
        expired = {**self.envelope, "expiresAt": 1}
        with self.assertRaises(BlockedError):
            gp.plan(self.db, self.root, "work", expired, factory=self.factory)
        with self.assertRaises(ValueError):
            gp.plan(self.db, self.root, "work", {**self.envelope, "extra": 1}, factory=self.factory)
        self.assertEqual(self.clients, [])

    def test_changed_envelope_and_directory_cannot_replay(self):
        self.plan()
        self.envelope["objective"] = "changed"
        with self.assertRaises(BlockedError):
            self.plan()
        self.envelope["objective"] = "research"
        with self.assertRaises(BlockedError):
            gp.plan(self.db, self.root/"other", "work", self.envelope, factory=self.factory)
        self.assertEqual(len(self.prompts()), 1)

    def test_channel_changed_before_prompt_stops_call(self):
        def hook(method):
            if method == "session/new":
                ChannelTasks(self.db).update_channel("work", instructions="changed")
        self.hook = hook
        self.assertEqual(self.plan()["state"], "stale_proposal")
        self.assertEqual(self.prompts(), [])
        with self.assertRaises(BlockedError):
            self.plan()

    def test_channel_changed_after_proposal_blocks_apply(self):
        r = self.plan()
        ChannelTasks(self.db).update_channel("work", instructions="changed")
        with self.assertRaises(BlockedError):
            self.apply(r["proposalDigest"])
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])

    def test_unbound_planner_does_not_create_request_or_call(self):
        cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], seat="muse.1", bindings=[], emergency_revoke=True)
        self.assertEqual(self.plan()["reason"], "planner_unconfigured")
        self.assertEqual(self.clients, [])
        self.assertEqual(ChannelTasks(self.db)._data.get("goalPlanning", {}), {})

    def test_preflight_wait_reuses_id_and_does_not_replay_prompt(self):
        self.behavior = {"preflight": {"code": 429}}
        self.assertEqual(self.plan()["state"], "resource_waiting")
        self.assertEqual(self.prompts(), [])
        record = gp.read_record(ChannelTasks(self.db), "request1")
        for p in (self.root/"resource-pools").glob("*.json"):
            p.unlink()
        self.behavior = {}
        self.assertEqual(self.plan()["state"], "proposal_ready")
        self.assertEqual(gp.read_record(ChannelTasks(self.db), "request1"), record)
        self.assertEqual(len(self.prompts()), 1)

    def test_unknown_or_missing_receipt_never_replayed(self):
        self.behavior = {"raise_after_prompt": True}
        self.assertEqual(self.plan()["state"], "reconciliation_required")
        self.assertEqual(self.plan()["state"], "reconciliation_required")
        gp.receipt_path(self.root, gp.read_record(ChannelTasks(self.db), "request1")).unlink()
        self.assertEqual(self.plan()["reason"], "missing_planning_receipt")
        self.assertEqual(len(self.prompts()), 1)

    def test_route_removed_after_proposal_blocks_application(self):
        r = self.plan()
        cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], seat="bing.1", bindings=[], emergency_revoke=True)
        with self.assertRaises(BlockedError):
            self.apply(r["proposalDigest"])
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])

    def test_private_planning_metadata_not_in_console_export(self):
        self.plan()
        self.assertNotIn("goalPlanning", ChannelTasks(self.db).export_console())
        self.assertNotIn("local-test", json.dumps(ChannelTasks(self.db).export_console()))

    def test_cli_unconfigured_does_not_call_model(self):
        cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], seat="muse.1", bindings=[], emergency_revoke=True)
        input_file = self.root/"request.json"
        input_file.write_text(json.dumps(self.envelope))
        p = subprocess.run([sys.executable, gp.__file__, "--db", str(self.db), "--data-dir", str(self.root), "plan", "--channel", "work", "--input", str(input_file)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["reason"], "planner_unconfigured")


if __name__ == "__main__":
    unittest.main()
