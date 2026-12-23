"""Roll back only the task ledger. Keep the original receipts, authorization and account."""
import json
import unittest
from unittest.mock import patch

from channel_tasks import BlockedError, ChannelTasks
import goal_runner
import goal_wakeup
import intent_entry
import spend_account
import step_proof
import task_text
import test_goal_repair
import test_goal_review
import test_manual_cost_proof
import test_owner_evidence


class StepHistory(unittest.TestCase):
    def setUp(self):
        self.budget = test_manual_cost_proof.CostProof()
        self.addCleanup(self.budget.doCleanups)

    def start(self, mode):
        if mode == "delegated":
            c = self.budget.fixture(test_owner_evidence.OwnerEvidence)
            # Use the normal owner setup through enrollment. Drive the actual
            # wake cycles one at a time so the snapshot precedes the chosen call.
            with patch.object(goal_wakeup, "cycle", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                c.finish()
            c.id = c.goal
            c.ids = ChannelTasks(c.db).get_task(c.id)["goalContract"]["stepIds"]
            tick = goal_runner.tick

            def simulated(*args, **kwargs):
                return tick(*args, **kwargs, factory=lambda *a: test_goal_review.GoalReviewTests.factory(c, *a))

            def advance():
                with patch.object(goal_runner, "tick", side_effect=simulated):
                    goal_wakeup.cycle(c.path)

            return c, advance

        c = self.budget.fixture(test_goal_review.GoalReviewTests)
        if mode == "fixed":
            c.contract = dict(c.contract, requestId="fixed")
            grant = intent_entry.Grant("owner", "p", str(c.db.resolve()), "work",
                                       intent_entry.digest(c.contract), 1, int(c.contract["expiresAt"]) + 1)
            _, row = intent_entry.submit(c.db, "work", c.contract, subject="owner", project="p",
                                         generation=1, mode="execute", grant=grant)
            c.id, c.ids = row["id"], row["goalContract"]["stepIds"]
        if mode != "unbudgeted":
            self.budget.enable(c, 3)
        return c, c.tick

    def accept(self, c):
        store = ChannelTasks(c.db)
        return store.accept_goal(c.id, expected_revision=store.get_task(c.id)["revision"],
                                 evidence="verified locally", data_dir=c.root)

    def rollback(self, mode, review, uncertain):
        c, advance = self.start(mode)
        if review:
            advance()
        before = c.db.read_bytes()
        if uncertain:
            c.behaviors = {"cx" if review else "oc": {"raise_after_prompt": True}}
        advance()
        c.behaviors = {}
        complete = c.db.read_bytes()
        run = ChannelTasks(c.db).get_task(c.ids["a"])["textExecution"]
        marker = run["autoReview"] if review else run
        success = "recorded" if review else "review_required"
        self.assertEqual(marker["status"], "reconciliation_required" if uncertain else success)
        path = c.root / "resource-receipts" / (marker["invocation"] + ".json")
        receipt = path.read_bytes()
        calls = c.prompts()
        self.assertEqual(len(calls), 1 + int(review) + int(mode == "delegated"))
        account = spend_account.status(c.root, pending=10)
        if mode != "unbudgeted":
            self.assertEqual(account["heldMicros"], 10 * len(calls))
            self.assertIn(marker["invocation"], [p["invocation"] for p in account["pending"]])

        c.db.write_bytes(before)
        for _ in range(2):
            advance()
        self.assertEqual(len(c.prompts()), len(calls))
        self.assertEqual(spend_account.status(c.root, pending=10), account)
        self.assertEqual(path.read_bytes(), receipt)
        task = ChannelTasks(c.db).get_task(c.ids["a"])
        self.assertNotEqual(task["state"], "completed")
        current = task.get("textExecution", {})
        self.assertNotIn("review", current)
        if not review:
            self.assertNotIn("outputDigest", current)
        with self.assertRaises(BlockedError):
            self.accept(c)
        if mode == "delegated":
            status = c.command("status")
            self.assertFalse(status.get("canAccept"))
            self.assertNotIn(status["phase"], ("waiting_user_acceptance", "user_accepted"))

        # Restoring the matching ledger must neither poison a valid call nor
        # convert an uncertain call into a retry.
        c.db.write_bytes(complete)
        advance()
        if uncertain:
            self.assertEqual(len(c.prompts()), len(calls))
            self.assertEqual(spend_account.status(c.root, pending=10), account)
        elif review:
            self.assertEqual(ChannelTasks(c.db).get_task(c.ids["a"])["state"], "completed")
            self.assertEqual(len(c.prompts()), len(calls))
        else:
            self.assertEqual(len(c.prompts()), len(calls) + 1)
            self.assertEqual(ChannelTasks(c.db).get_task(c.ids["a"])["textExecution"]["review"]["method"], "model")

    def test_task_only_restore_cannot_resend_or_adopt_an_unregistered_call(self):
        for mode in ("manual", "fixed", "delegated", "unbudgeted"):
            for review in (False, True):
                for uncertain in (True, False):
                    with self.subTest(mode=mode, review=review, uncertain=uncertain):
                        self.rollback(mode, review, uncertain)

    def test_task_only_restore_cannot_erase_uncertain_review_before_operator_approval(self):
        for mode in ("manual", "fixed", "unbudgeted"):
            with self.subTest(mode=mode):
                c, advance = self.start(mode)
                advance()
                before = c.db.read_bytes()
                c.behaviors = {"cx": {"raise_after_prompt": True}}
                advance()
                self.assertEqual(c.task()["textExecution"]["autoReview"]["status"], "reconciliation_required")
                c.db.write_bytes(before)
                row = c.task()
                with self.assertRaises(BlockedError):
                    task_text.review_task(c.db, c.root, row["id"], reviewer="menxia.1", approved=True,
                                          evidence="checked", expected_revision=row["revision"],
                                          output_digest=row["textExecution"]["outputDigest"])
                self.assertNotIn("review", c.task()["textExecution"])
                self.assertEqual(len(c.prompts()), 2)

    def test_lost_operator_evidence_prevents_signing_until_restored(self):
        c = self.budget.single(False)
        self.budget.enable(c, 3)
        c.tick()
        c.approve("a")
        self.assertEqual(c.tick()["phase"], "waiting_user_acceptance")
        complete = c.db.read_bytes()
        store = ChannelTasks(c.db)
        store._task_ref(c.ids["a"])["textExecution"]["review"].pop("evidence")
        store.save()
        with self.assertRaises(BlockedError):
            self.accept(c)
        self.assertFalse(step_proof.current(ChannelTasks(c.db), c.root, [c.task("a")]))
        c.db.write_bytes(complete)
        self.assertEqual(self.accept(c)["state"], "completed")
        self.assertEqual(len(c.prompts()), 1)

    def test_repair_keeps_prior_calls_and_allows_new_author_and_review(self):
        c = self.budget.fixture(test_goal_repair.GoalRepairTests)
        self.budget.enable(c, 3)
        rejected = c.reject(True)["textExecution"]
        c.tick()
        c.verdict = json.dumps(dict(decision="approve", evidence="corrected", conditions=[]))
        for _ in range(3):
            c.tick()
        self.assertEqual(c.task()["state"], "completed")
        self.assertEqual(c.task()["textAttemptHistory"][0]["execution"], rejected)
        self.assertEqual([s for s, _ in c.prompts()], ["oc", "cx", "oc", "cx"])
        self.assertEqual(spend_account.status(c.root)["heldMicros"], 40)
