"""Isolated delegated ledger. Real authorized dispatch with local fake transports."""
import json
from unittest import TestCase
from unittest.mock import patch

import accepted_cost
from channel_tasks import ChannelTasks
import delegated_goal
import goal_runner
import goal_wakeup as wake
import repair_evidence
import spend_account
import test_goal_review
import test_owner_evidence


class RepairEvidence(TestCase):
    def setUp(self):
        case = self.case = test_owner_evidence.OwnerEvidence()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.rule["repairLimit"] = 2
        with patch.object(wake, "cycle", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            case.finish()
        self.config = wake.read_config(case.path)
        self.row, = self.config["goals"]
        self.ids = self.root()["goalContract"]["stepIds"]
        tick = goal_runner.tick

        def simulated(*args, **kwargs):
            return tick(*args, **kwargs, factory=lambda *a: test_goal_review.GoalReviewTests.factory(case, *a))

        self.enterContext(patch.object(goal_runner, "tick", side_effect=simulated))

    def root(self):
        return ChannelTasks(self.case.db).get_task(self.case.goal)

    def task(self, key):
        return ChannelTasks(self.case.db).get_task(self.ids[key])

    def run_cycles(self, count, verdict="approve"):
        self.case.verdict = json.dumps(dict(decision=verdict, evidence="checked", conditions=[]))
        for _ in range(count):
            result = wake.cycle(self.case.path)
            self.assertEqual(result["state"], "action_processed", result)

    def verify(self, pending=None):
        return repair_evidence.verify(self.config, self.row, self.root(), pending=pending)

    def test_repeated_rejection_proves_prior_attempts_and_costs(self):
        self.run_cycles(2, "reject")
        self.assertTrue(self.verify(self.ids["a"]))
        self.run_cycles(3, "reject")
        self.assertTrue(self.verify(self.ids["a"]))
        self.run_cycles(7)
        proof = delegated_goal.evidence(self.config, self.row, self.root())
        self.assertTrue(proof["ready"], proof)
        self.assertIn("repairHistoryDigest", proof["items"]["a"])
        self.assertNotIn("repairHistoryDigest", proof["items"]["b"])
        self.assertEqual(spend_account.status(self.case.root)["heldMicros"], 90)
        self.assertEqual(len(self.case.prompts()), 9)
        store = ChannelTasks(self.case.db)
        store.accept_goal(self.case.goal, expected_revision=self.root()["revision"],
                          delegation_snapshot=proof["snapshot"], data_dir=self.case.root, evidence="offline check")
        self.assertEqual(delegated_goal.evidence(self.config, self.row, self.root())["snapshot"], proof["snapshot"])
        # The old plan snapshot alone must not rescue modified history after signing.
        store = ChannelTasks(self.case.db)
        store._task_ref(self.ids["a"])["textAttemptHistory"][0]["execution"]["autoReview"]["rootRevision"] += 1
        store.save()
        self.assertNotEqual(delegated_goal.evidence(self.config, self.row, self.root())["snapshot"], proof["snapshot"])

    def test_repair_preserves_dependency_and_historical_originals(self):
        self.run_cycles(3)
        self.run_cycles(2, "reject")
        self.assertTrue(self.verify(self.ids["b"]))
        a = self.task("a")["textExecution"]
        b = self.task("b")["textExecution"]
        paths = [self.case.root / "resource-receipts" / (item["invocation"] + ".json")
                 for run in (a, b) for item in (run, run["autoReview"])]
        for step in ("before", "after"):
            if step == "after":
                self.run_cycles(1)
            pending = self.ids["b"] if step == "before" else None
            for path in paths:
                with self.subTest(stage=step, path=path.name):
                    held = path.with_suffix(".held")
                    path.rename(held)
                    try:
                        self.assertFalse(self.verify(pending))
                    finally:
                        held.rename(path)
                    self.assertTrue(self.verify(pending))
        self.assertEqual(len(self.case.prompts()), 5)

    def test_tampering_with_prior_chain_prevents_dispatch(self):
        self.run_cycles(3, "reject")
        db = self.case.db
        original = db.read_bytes()
        for field in ("output", "inputDigest", "approved", "method", "decision", "removed"):
            with self.subTest(field=field):
                store = ChannelTasks(db)
                history = store._task_ref(self.ids["a"])["textAttemptHistory"]
                prior = history[0]
                run = prior["execution"]
                if field == "removed":
                    history.clear()
                elif field == "output":
                    prior["output"] = "changed"
                elif field == "inputDigest":
                    run[field] = "0"*64
                elif field == "decision":
                    run["review"]["modelEvidence"][field] = "conditional"
                else:
                    run["review"][field] = True if field == "approved" else "operator"
                store.save()
                self.assertFalse(self.verify())
                self.assertFalse(delegated_goal.dispatchable(self.config, self.row, self.root()))
                db.write_bytes(original)
        self.assertTrue(self.verify())
        self.assertEqual(len(self.case.prompts()), 3)

    def test_prior_charge_must_exist_even_if_later_calls_match(self):
        self.run_cycles(3, "reject")
        self.run_cycles(3)
        run = self.task("a")["textAttemptHistory"][0]["execution"]
        scope = self.root()["goalContract"]["contract"]
        latest = self.task("a")["textExecution"]
        calls = [latest["invocation"], latest["autoReview"]["invocation"]]

        def match():
            return accepted_cost.receipts_match(self.case.db, self.case.root, scope, calls,
                                                unit="CNY", keys={"a"}, goal_id=self.case.goal)

        self.assertTrue(match())
        with spend_account._connection(self.case.root, write=True) as db:
            key = (run["autoReview"]["invocation"],)
            db.execute("DELETE FROM charges WHERE invocation=?", key)
            db.execute("DELETE FROM witness.events WHERE invocation=?", key)
            db.execute("UPDATE balance SET held=held-10")
            self.assertTrue(spend_account.reconciled(db, spend_account._balance(db)))
        self.assertFalse(match())
        self.assertFalse(self.verify())
        self.assertEqual(len(self.case.prompts()), 5)

    def test_historical_self_review_cannot_fund_current_delivery(self):
        self.run_cycles(2, "reject")
        self.run_cycles(7)
        args = self.case.db, self.case.root, self.root()["goalContract"]["contract"]
        _, _, ids = accepted_cost._active_calls(*args)
        self.assertTrue(accepted_cost.receipts_match(*args, ids))
        store = ChannelTasks(self.case.db)
        child = store._task_ref(self.ids["a"])
        prior = child["textAttemptHistory"][0]["execution"]
        self.assertNotEqual(prior["invocation"], prior["autoReview"]["invocation"])
        prior["autoReview"]["reviewer"] = prior["seat"]
        store.save()
        with self.assertRaisesRegex(ValueError, "self review"):
            accepted_cost._active_calls(*args)
        self.assertFalse(accepted_cost.receipts_match(*args, ids))
