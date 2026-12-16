import copy
import json
import tempfile
import time
import unittest
from pathlib import Path

import goal_planner as gp
import goal_runner as gr
import model_resources as mr
import resource_config as cfg
import task_text as tt
from channel_tasks import ChannelTasks, BlockedError, RevisionConflictError
from channels import goal_contract as gc
from test_model_resources import Fake, policy, binding


class ReplanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "tasks.json"
        store = ChannelTasks(self.db)
        store.create_channel("work", "muse.1", instructions="brief", members=["bing.1", "li_ritual.1"], channel_id="work")
        self.contract = {"requestId": "root", "authorizationRef": "auth", "originalInput": "原始需求\n ",
                         "objective": "report", "boundaries": "read-only", "acceptance": "reviewed", "expiresAt": time.time()+3600,
                         "maxDispatches": 5, "retryDelaySec": 30, "steps": [
                             {"key": "a", "seat": "bing.1", "action": "research", "instruction": "A", "effort": "min", "dependsOn": []},
                             {"key": "b", "seat": "li_ritual.1", "action": "document", "instruction": "B", "effort": "min", "dependsOn": ["a"]}]}
        self.goal = store.create_goal("work", self.contract)
        self.id = self.goal["id"]
        self.ids = self.goal["goalContract"]["stepIds"]
        sources = {"version": 1, "sources": [policy("oc", "opencode", "pool", "oc/model")]}
        rev = cfg.change(self.root, mr, cfg.snapshot(self.root, mr)[3], sources=sources)
        for seat in ("muse.1", "bing.1", "li_ritual.1"):
            rev = cfg.change(self.root, mr, rev, seat=seat, bindings=[binding("oc", "opencode", "oc/model")])
        self.output = "reply"
        self.clients = []
        self.hook = None
        self.behavior = {}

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

    def prompts(self):
        return [json.loads(p["prompt"][0]["text"]) for c in self.clients for m, p in c.calls if m == "session/prompt"]

    def current(self):
        return ChannelTasks(self.db).get_task(self.id)

    def task(self, key):
        return ChannelTasks(self.db).get_task(self.current()["goalContract"]["stepIds"][key])

    def tick(self):
        return gr.tick(self.db, self.root, self.id, limit=1, factory=self.factory)

    def approve(self, key):
        task = self.task(key)
        tt.review_task(self.db, self.root, task["id"], reviewer="menxia.1", output_digest=task["textExecution"]["outputDigest"],
                       approved=True, evidence="test review", expected_revision=task["revision"])

    def finish_a(self):
        self.tick()
        self.approve("a")
        self.tick()
        self.assertEqual(self.task("a")["state"], "completed")

    def revise(self, steps, snapshot=None):
        store = ChannelTasks(self.db)
        return store.revise_goal_plan(self.id, steps=steps, expected_snapshot=snapshot or gc.plan_snapshot(store, store.get_task(self.id)), evidence="local test")

    def replacement(self):
        return [copy.deepcopy(self.contract["steps"][0]), {**self.contract["steps"][1], "key": "c", "instruction": "C"}]

    def replan(self, reason="new evidence"):
        return gp.replan(self.db, self.root, self.id, reason, factory=self.factory)

    def test_model_replan_reuses_accepted_result_and_retires_unstarted(self):
        self.finish_a()
        accepted = self.task("a")
        self.output = json.dumps({"steps": self.replacement()})
        proposal = self.replan()
        self.assertEqual(proposal["state"], "proposal_ready")
        self.assertEqual(self.replan(), proposal)
        context = self.prompts()[-1]["revisionContext"]
        self.assertEqual(context["acceptedOutputs"], [{"key": "a", "output": "reply", "outputDigest": accepted["textExecution"]["outputDigest"]}])
        self.assertEqual(self.task("a"), accepted)
        self.assertEqual(self.current()["goalContract"]["planRevision"] if "planRevision" in self.current()["goalContract"] else 1, 1)
        r = gp.apply_replan(self.db, self.root, self.id, 1, proposal["proposalDigest"])
        self.assertEqual((r["goalVersion"], r["planRevision"], r["retiredStepCount"]), (1, 2, 1))
        self.assertEqual(gp.apply_replan(self.db, self.root, self.id, 1, proposal["proposalDigest"]), r)
        self.assertEqual(self.task("a"), accepted)
        old_b = ChannelTasks(self.db).get_task(self.ids["b"])
        self.assertEqual(old_b["state"], "cancelled")
        self.assertTrue(old_b["goalStep"]["retired"])
        self.assertEqual(self.current()["goalContract"]["dispatchCount"], 1)
        self.assertEqual(ChannelTasks(self.db).create_goal("work", self.contract)["id"], self.id)
        self.output = "final report"
        self.tick()
        self.assertEqual(self.prompts()[-1]["goal"]["dependencies"][0]["output"], "reply")
        self.approve("c")
        self.assertEqual(self.tick()["phase"], "waiting_user_acceptance")
        view = gr.status(self.db, self.id)
        self.assertEqual(view["dispatchCount"], 2)
        ChannelTasks(self.db).accept_goal(self.id, expected_revision=view["revision"], evidence="user acceptance test")
        self.assertEqual(gr.status(self.db, self.id)["phase"], "user_accepted")
        self.assertEqual(len(self.prompts()), 3)  # A, Muse revision, C; never B.

    def test_modify_unstarted_step_keeps_task_id_and_original_authority(self):
        steps = copy.deepcopy(self.contract["steps"])
        steps[1].update(instruction="new B", seat="bing.1", action="research", dependsOn=[])
        before = self.task("b")
        row = self.revise(steps)
        self.assertEqual(self.task("b")["id"], before["id"])
        self.assertEqual(self.task("b")["owner"], "bing.1")
        self.assertGreater(self.task("b")["revision"], before["revision"])
        self.assertEqual({k:v for k,v in row["goalContract"]["contract"].items() if k != "steps"}, {k:v for k,v in self.contract.items() if k != "steps"})
        self.assertEqual(row["goalContract"]["planHistory"][0]["steps"], self.contract["steps"])

    def test_noop_revision_does_not_write_or_increment(self):
        before = self.db.read_bytes()
        self.revise(self.contract["steps"])
        self.assertEqual(self.db.read_bytes(), before)

    def test_attempted_step_cannot_change_even_after_review(self):
        self.finish_a()
        steps = copy.deepcopy(self.contract["steps"])
        steps[0]["instruction"] = "different A"
        with self.assertRaises(BlockedError):
            self.revise(steps)
        self.output = json.dumps({"steps": steps})
        self.assertEqual(self.replan()["state"], "invalid_proposal")
        self.assertEqual(self.replan()["state"], "invalid_proposal")
        self.assertEqual(len(self.prompts()), 2)

    def test_pending_decision_and_manual_pause_cannot_be_retired(self):
        store = ChannelTasks(self.db)
        store.add_attention("approval", "do B?", task_id=self.ids["b"])
        with self.assertRaises(BlockedError):
            self.revise(self.replacement())
        store = ChannelTasks(self.db)
        item = store.attention_queue()[0]
        store.decide_approval(item["id"], False)
        with self.assertRaises(BlockedError):
            self.revise(self.replacement())

    def test_cancelled_unstarted_can_retire_but_not_reactivate(self):
        ChannelTasks(self.db).cancel(self.ids["b"])
        with self.assertRaises(BlockedError):
            steps = copy.deepcopy(self.contract["steps"])
            steps[1]["instruction"] = "retry B"
            self.revise(steps)
        self.revise(self.replacement())
        with self.assertRaises(BlockedError):
            self.revise(self.contract["steps"])

    def test_snapshot_includes_child_attention_even_without_root_revision(self):
        snapshot = gr.status(self.db, self.id)["planSnapshot"]
        ChannelTasks(self.db).add_attention("reply", "new message", task_id=self.ids["b"])
        with self.assertRaises(RevisionConflictError):
            self.revise(self.replacement(), snapshot)

    def test_inflight_or_uncertain_execution_blocks_replan(self):
        self.behavior = {"raise_after_prompt": True}
        self.tick()
        self.assertEqual(self.task("a")["textExecution"]["status"], "reconciliation_required")
        with self.assertRaises(BlockedError):
            self.revise(self.replacement())
        with self.assertRaises(BlockedError):
            self.replan()
        self.assertEqual(len(self.prompts()), 1)

    def test_remaining_dispatch_limit_applies_to_new_steps(self):
        self.behavior = {"preflight": {"code": 429}}
        self.tick()
        steps = copy.deepcopy(self.contract["steps"])
        for i in range(3):
            steps.append({**steps[1], "key": "extra"+str(i), "dependsOn": []})
        with self.assertRaises(BlockedError):
            self.revise(steps)
        self.assertEqual(self.current()["goalContract"]["dispatchCount"], 1)

    def test_proposal_invalidated_by_changed_child_before_apply(self):
        self.output = json.dumps({"steps": self.replacement()})
        r = self.replan()
        ChannelTasks(self.db).pause(self.ids["b"])
        with self.assertRaises(BlockedError):
            gp.apply_replan(self.db, self.root, self.id, 1, r["proposalDigest"])
        with self.assertRaises(BlockedError):
            self.replan()
        self.assertEqual(len(self.prompts()), 1)

    def test_pause_during_revision_preflight_prevents_prompt(self):
        self.output = json.dumps({"steps": self.replacement()})
        def hook(method):
            if method == "session/new":
                ChannelTasks(self.db).pause(self.id)
        self.hook = hook
        self.assertEqual(self.replan()["state"], "stale_proposal")
        self.assertEqual(self.prompts(), [])

    def test_preflight_wait_retry_uses_same_revision_request(self):
        self.behavior = {"preflight": {"code": 429}}
        self.assertEqual(self.replan()["state"], "resource_waiting")
        record = ChannelTasks(self.db)._data["goalReplanning"][gp.revision_key(self.id, 1)]
        for p in (self.root/"resource-pools").glob("*.json"):
            p.unlink()
        self.behavior = {}
        self.output = json.dumps({"steps": self.replacement()})
        self.assertEqual(self.replan()["state"], "proposal_ready")
        self.assertEqual(ChannelTasks(self.db)._data["goalReplanning"][gp.revision_key(self.id, 1)], record)
        self.assertEqual(len(self.prompts()), 1)

    def test_unverified_previous_replanning_receipt_is_not_replayed(self):
        self.output = json.dumps({"steps": self.replacement()})
        self.replan()
        record = ChannelTasks(self.db)._data["goalReplanning"][gp.revision_key(self.id, 1)]
        gp.receipt_path(self.root, record).unlink()
        self.assertEqual(self.replan()["state"], "reconciliation_required")
        self.assertEqual(len(self.prompts()), 1)


if __name__ == "__main__":
    unittest.main()
