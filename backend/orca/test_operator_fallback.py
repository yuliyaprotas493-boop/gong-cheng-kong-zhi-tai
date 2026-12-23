"""Manual review after failed automation must retain every prior call and its cost."""
import json
import unittest
from unittest.mock import patch

from channel_tasks import BlockedError, ChannelTasks
import goal_runner
import model_resources as mr
import step_proof
import task_text
import test_goal_review as fixture
import test_manual_cost_proof as budgets


class Fallback(unittest.TestCase):
    enable = budgets.CostProof.enable
    restore = budgets.CostProof.restore
    snapshot = budgets.CostProof.snapshot

    def setUp(self):
        c = self.c = fixture.GoalReviewTests()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.enable(c, 3)
        c.tick()
        self.before_review = self.snapshot(c)

    def manual(self):
        row = self.c.task()
        return task_text.review_task(self.c.db, self.c.root, row['id'], reviewer='menxia.1', approved=True,
                                     evidence='独立核对原文', expected_revision=row['revision'],
                                     output_digest=row['textExecution']['outputDigest'])

    def invalid(self):
        with patch.object(self.c, "verdict", "invalid"):
            self.assertEqual(self.c.tick()["actions"][0]["state"], "invalid_review")
        marker = self.c.task()["textExecution"]["autoReview"]
        return self.c.root / "resource-receipts" / (marker["invocation"] + ".json")

    def finish(self):
        c = self.c
        for _ in range(4):
            report = c.tick()
        self.assertEqual(report["phase"], "waiting_user_acceptance")
        self.assertEqual(c.task("b")["state"], "completed")
        return report["revision"]

    def test_continues_through_delivery_and_signature_and_preserves_both_attempts(self):
        c = self.c
        path = self.invalid()
        original = path.read_bytes()
        run = self.manual()["textExecution"]
        self.assertEqual(run["autoReview"]["fallbackDigest"], run["review"]["priorReviewDigest"])
        self.assertNotIn("modelEvidence", run["review"])
        revision = self.finish()
        self.assertEqual([s for s, _ in c.prompts()], ["oc", "cx", "oc", "cx"])
        self.assertEqual(path.read_bytes(), original)
        mr.atomic_json(path, dict(json.loads(original), output="other invalid report"))
        self.assertFalse(step_proof.current(ChannelTasks(c.db), c.root, [c.task()]))
        self.assertEqual(goal_runner.status(c.db, c.id)["phase"], "blocked")
        with self.assertRaises(BlockedError):
            ChannelTasks(c.db).accept_goal(c.id, expected_revision=revision, evidence="test")
        path.write_bytes(original)
        ChannelTasks(c.db).accept_goal(c.id, expected_revision=revision, evidence="test")
        self.assertEqual(goal_runner.status(c.db, c.id)["phase"], "user_accepted")

    def test_missing_prior_cost_blocks_review_and_local_finalization(self):
        c = self.c
        self.invalid()
        full = self.snapshot(c)
        self.restore(c, self.before_review)
        with self.assertRaises(BlockedError):
            self.manual()
        self.restore(c, full)
        self.manual()
        self.restore(c, self.before_review)
        self.assertEqual(c.tick()["actions"][0]["state"], "requires_recheck")
        self.assertNotEqual(c.task()["state"], "completed")
        self.assertEqual(len(c.prompts()), 2)
        self.restore(c, full)
        self.finish()

    def test_rejects_manual_during_uncertain_review(self):
        c = self.c
        c.behaviors = {"cx": {"raise_after_prompt": True}}
        c.tick()
        self.assertEqual(c.task()["textExecution"]["autoReview"]["status"], "reconciliation_required")
        self.assert_blocked()

    def test_review_crash_is_not_an_invitation_to_replace_a_pending_verdict(self):
        c = self.c
        with patch.object(ChannelTasks, "record_text_review", side_effect=SystemExit), self.assertRaises(SystemExit):
            c.tick()
        self.assert_blocked()
        self.assertEqual(c.tick()["actions"][0]["state"], "review_recorded")
        self.assertEqual(len(c.prompts()), 2)

    def assert_blocked(self):
        c = self.c
        before = c.db.read_bytes()
        with self.assertRaises(BlockedError):
            self.manual()
        self.assertEqual(c.db.read_bytes(), before)
        self.assertEqual(len(c.prompts()), 2)

    def test_legacy_failed_marker_does_not_authorize_overriding_a_valid_model_report(self):
        c = self.c
        path = self.invalid()
        store = ChannelTasks(c.db)
        del store._task_ref(c.ids['a'])['textExecution']['autoReview']['fallbackDigest']
        store.save()
        original = path.read_bytes()
        mr.atomic_json(path, dict(json.loads(original), output=c.verdict))
        self.assert_blocked()
        path.write_bytes(original)
        self.manual()
        self.finish()
