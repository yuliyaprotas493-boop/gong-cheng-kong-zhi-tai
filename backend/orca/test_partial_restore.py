"""Restoring the task volume does not rewind the resource or budget volume."""
import shutil
import unittest

from channel_tasks import ChannelTasks, BlockedError
import goal_review
import spend_account
import test_goal_repair
import test_replan_history


def task_volume(c):
    index = c.db.with_name(c.db.name + ".step-history")
    earlier = c.root / "old-index"
    before = c.db.read_bytes()
    if index.exists():
        shutil.copytree(index, earlier)

    def restore():
        current = c.db.read_bytes()
        c.db.write_bytes(before)
        index.rename(c.root / "latest-index")
        if earlier.exists():
            earlier.rename(index)

        def resume():
            if index.exists():
                index.rename(earlier)
            (c.root / "latest-index").rename(index)
            c.db.write_bytes(current)

        return resume
    return restore


class PartialRestore(unittest.TestCase):
    def setUp(self):
        self.fixture = test_replan_history.ReplanHistory()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_renamed_step_requires_its_original_request_and_resource_evidence(self):
        for budget, keep in ((False, True), (True, True), (True, False)):
            with self.subTest(budget=budget, receipts=keep):
                c, replacement = self.fixture.start(budget)
                restore = task_volume(c)
                c.revise(replacement)
                self.fixture.interrupt(c, "c")
                account = spend_account.status(c.root, pending=10)
                resume = restore()
                if not keep:
                    (c.root / "resource-receipts").rename(c.root / "offline")
                for _ in range(2):
                    view = c.tick()
                    self.assertIn("reconciliation_required", {v["state"] for v in view["steps"]})
                with self.assertRaises(BlockedError):
                    c.revise(replacement)
                self.assertNotIn("textExecution", c.task("a"))
                self.assertEqual(len(c.prompts()), 1)
                self.assertEqual(spend_account.status(c.root, pending=10), account)
                if not keep:
                    (c.root / "offline").rename(c.root / "resource-receipts")
                resume()
                c.tick()
                self.assertEqual(len(c.prompts()), 1)

    def test_cannot_sign_old_output_after_losing_repair_claim(self):
        for budget in (False, True):
            with self.subTest(budget=budget):
                c = self.fixture.budget.fixture(test_goal_repair.GoalRepairTests)
                if budget:
                    self.fixture.budget.enable(c, 3)
                c.tick(auto=False)
                restore = task_volume(c)
                self.fixture.decide(c, False)
                row = c.task()
                goal_review.request_manual_repair(c.db, c.root, row["id"], limit=1,
                                                  output_digest=row["textExecution"]["outputDigest"],
                                                  expected_revision=row["revision"])
                c.behaviors = {"oc": {"raise_after_prompt": True}}
                c.tick(auto=False, manual_dispatch=True)
                self.assertEqual(c.task()["textExecution"]["status"], "reconciliation_required")
                restore()
                with self.assertRaises(BlockedError):
                    self.fixture.decide(c, True)
                c.tick()
                self.assertEqual(len(c.prompts()), 2)
                self.assertNotIn("review", c.task()["textExecution"])
                with self.assertRaises(BlockedError):
                    self.fixture.accept(c)

    def test_same_content_for_another_request_is_not_a_retry(self):
        c, _ = self.fixture.start()
        self.fixture.interrupt(c, "a")
        first = c.task("a")["textExecution"]["invocation"]
        row = ChannelTasks(c.db).create_goal("work", dict(c.contract, requestId="different"))
        c.id, c.ids = row["id"], row["goalContract"]["stepIds"]
        c.tick()
        self.assertEqual(c.task("a")["textExecution"]["status"], "review_required")
        self.assertNotEqual(first, c.task("a")["textExecution"]["invocation"])
        self.assertEqual(c.prompts()[0], c.prompts()[1])
