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

    def test_proposal_identity_is_bound_to_goal_and_prompt(self):
        self.finish()
        self.check_proof(True)
        store = ChannelTasks(self.db)
        key, = store._data["goalReplanning"]
        original = store._data["goalReplanning"][key]
        for field, value in [
                ("goalId", "other"), ("channelId", "other"), ("scope", "other"),
                ("envelope", dict(original["envelope"], requestId="other")),
                ("replanContext", {}), ("replanContext", dict(original["replanContext"], reason="other")),
                ("planRevision", 2), ("planRevision", True),
                ("key", "other:1")]:
            with self.subTest(field=field, value=value):
                store._data["goalReplanning"] = ({value: original} if field == "key" else
                                                  {key: dict(original, **{field: value})})
                store.save()
                self.check_proof(False)
        store._data["goalReplanning"] = {key: original}
        store.save()
        self.check_proof(True)

    def test_explicit_ids_and_pending_accounting(self):
        import test_accepted_cost

        self.finish()
        contract = ChannelTasks(self.db).get_task(self.goal)["goalContract"]["contract"]
        args = self.db, self.root, contract
        calls, plan, ids = accepted_cost._active_calls(*args)
        work = ids - {self.name}
        match = accepted_cost.receipts_match
        self.assertTrue(match(*args, ids))
        self.assertFalse(match(*args, work))
        self.assertTrue(match(*args, work, ledger_replans=True))
        self.assertFalse(match(*args, work, ledger_replans=1))
        self.assertFalse(match(*args, work | {"replan-" + "0"*64}))
        self.assertFalse(match(*args, [], keys=set()))
        self.assertTrue(match(*args, [self.name], keys=set()))
        for row in spend_account.status(self.root, pending=100)["pending"]:
            name = row["invocation"]
            if name != self.name:
                spend_account.settle(self.root, name, 3, accepted_cost.digest(["simulated", name]))
        report = accepted_cost.report(self.path, "CNY")
        self.assertEqual(report["pendingCount"], 1)
        self.assertEqual(report["stages"]["replan"]["pendingCount"], 1)
        self.assertFalse(report["completeAccounting"])
        self.assertTrue(match(*args, ids))
        test_accepted_cost.settle(self.root, amount=3)
        paid = accepted_cost.report(self.path, "CNY")
        self.assertTrue(paid["completeAccounting"])
        self.assertEqual(paid["stages"]["replan"]["settledMicros"], "3")
        self.assertEqual(int(paid["settledMicros"]), int(report["settledMicros"]) + 3)

    def test_substituted_id_with_matching_receipt_rejected_before_charge(self):
        self.finish()
        store = ChannelTasks(self.db)
        contract = store.get_task(self.goal)["goalContract"]["contract"]
        record, = store._data["goalReplanning"].values()
        replacement = "replan-" + "0"*64
        receipt = accepted_cost._receipt(self.root, self.name)
        path = self.root / "resource-receipts" / (replacement + ".json")
        path.write_text(json.dumps(dict(receipt, invocation=replacement)))
        record["invocation"] = replacement
        store.save()
        self.assertEqual(accepted_cost._receipt(self.root, replacement)["fingerprint"],
                         goal_planner.receipt_fingerprint(record))
        with self.assertRaisesRegex(ValueError, "revision identity changed"):
            accepted_cost._active_calls(self.db, self.root, contract)
        self.check_proof(False)

    def test_two_proposals_validate_each_mode_before_reading_charges(self):
        from unittest.mock import patch
        # Isolate ID selection from the single-proposal policy and billing.
        names = {"proposal1", "proposal2"}
        current = {"author", "review"} | names
        calls = {name: ("replan" if name in names else "work",) for name in current}

        class ReachedBilling(Exception):
            pass

        def check(ids, ledger):
            return accepted_cost.receipts_match("db", ".", {}, ids, ledger_replans=ledger)

        with patch.object(accepted_cost, "_active_calls", return_value=(calls, "plan", current)), patch.object(
                spend_account, "scope", side_effect=ReachedBilling):
            for ledger in (True, False):
                with self.subTest(ledger=ledger):
                    with self.assertRaises(ReachedBilling):
                        check(current - names if ledger else current, ledger)
                    for name in names:
                        self.assertFalse(check(current - {name}, ledger))
                    self.assertFalse(check(current if ledger else current - names, ledger))
