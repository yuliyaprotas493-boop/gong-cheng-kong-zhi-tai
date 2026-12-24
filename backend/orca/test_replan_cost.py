"""Historical proposals in a temporary delegated ledger, with simulated clients."""
import hashlib
import json
import unittest

import accepted_cost
import delegated_goal
import goal_planner
import goal_wakeup
import spend_account
import test_owner_evidence as owners
from channel_tasks import ChannelTasks


class ReplanCost(unittest.TestCase):
    setUp = owners.OwnerEvidence.setUp
    intake = owners.OwnerEvidence.intake
    api = owners.OwnerEvidence.api
    factory = owners.OwnerEvidence.factory
    prompts = owners.OwnerEvidence.prompts
    finish = owners.OwnerEvidence.finish

    def begin(self):
        owners.OwnerEvidence.begin(self)
        # Current delegations forbid new proposals. Simulate a pre-existing
        # proposal using the normal planner and its real local spend ledger.
        store = ChannelTasks(self.db)
        plan = store._data["goalPlanning"][self.envelope["requestId"]]
        key = goal_planner.revision_key(self.goal, 1)
        self.name = "replan-" + hashlib.sha256((str(self.db.resolve()) + "\0" + key).encode()).hexdigest()
        record = {k: plan[k] for k in ("channelId", "channelBrief", "scope", "eligible", "envelope")}
        record.update(goalId=self.goal, invocation=self.name, planRevision=1,
                      replanContext=dict(reason="revision", previousSteps=self.steps))
        store._data["goalReplanning"] = {key: record}
        store.save()
        registry, index, _, generation = goal_planner.tt.fence.snapshot(
            self.root, goal_planner.mr, goal_planner.cfg)
        allocation = spend_account.stages.Allocation(spend_account.scope(self.db, self.envelope), "replan")
        goal_planner.mr.run_bound(self.root, index, registry["seats"]["muse.1"]["bindings"],
                                  self.name, goal_planner.prompt_for(record), seat="muse.1",
                                  action="strategy", effort="max", factory=self.factory,
                                  spend_scope=allocation, dispatch_generation=generation)

    def check_proof(self, expected):
        config = goal_wakeup.read_config(self.path)
        task = ChannelTasks(self.db).get_task(self.goal)
        args = config, self.row, task
        self.assertIs(delegated_goal.dispatchable(*args), expected)
        proof = delegated_goal.evidence(*args, readonly=True)
        self.assertIs(proof["snapshot"] is not None, expected)

    def test_revision_requires_receipt_and_published_charge(self):
        self.finish()
        self.check_proof(True)
        with self.db.open("ab") as stream:
            stream.write(b" " * 262144)
        self.check_proof(True)
        self.check_proof(True)
        contract = ChannelTasks(self.db).get_task(self.goal)["goalContract"]["contract"]
        calls, _, current = accepted_cost._active_calls(self.db, self.root, contract, set(), self.goal)
        self.assertEqual(current, {self.name})
        self.assertEqual(calls[self.name][0], "replan")
        path = self.root / "resource-receipts" / (self.name + ".json")
        saved = path.read_bytes()
        path.unlink()
        self.check_proof(False)
        for change in (dict(state="in_flight"), dict(fingerprint="0" * 64)):
            with self.subTest(change=change):
                path.write_text(json.dumps(dict(json.loads(saved), **change)))
                self.check_proof(False)
        path.write_bytes(saved)
        self.check_proof(True)
        with spend_account._connection(self.root, write=True) as db:
            db.execute("UPDATE charges SET published=0 WHERE invocation=?", (self.name,))
        self.check_proof(False)
        with spend_account._connection(self.root, write=True) as db:
            db.execute("DELETE FROM charges WHERE invocation=?", (self.name,))
        self.check_proof(False)

    def test_applied_revision_is_outside_delegation(self):
        self.finish()
        store = ChannelTasks(self.db)
        store._data["tasks"][self.goal]["goalContract"]["planRevision"] = 2
        store.save()
        self.check_proof(False)
