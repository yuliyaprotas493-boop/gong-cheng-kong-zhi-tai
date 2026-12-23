"""Revoke a real local configuration while simulated clients are still running."""
import json
import unittest
from unittest.mock import patch

import contextlib
import time
import model_resources as mr
import resource_config as cfg
import task_text as tt
import test_goal_review as review
import test_goal_planner as planner
import test_task_text as text
from channel_tasks import BlockedError, ChannelTasks


def revoke_restore(root, seat):
    _, registry, _, expected = cfg.snapshot(root, mr)
    bindings = registry["seats"][seat]["bindings"]
    next_revision = cfg.change(root, mr, expected, seat=seat, bindings=[], emergency_revoke=True)
    restored = cfg.change(root, mr, next_revision, seat=seat, bindings=bindings)
    if restored != expected:
        raise AssertionError("fixture must restore the original policy contents")


class Generation(unittest.TestCase):
    setUp = text.TaskTextTests.setUp
    factory = text.TaskTextTests.factory
    current = text.TaskTextTests.current
    prompts = text.TaskTextTests.prompts
    run_task = text.TaskTextTests.run_task

    def test_reissued_bindings_cannot_adopt_previous_result(self):
        self.hook = lambda method, _: revoke_restore(self.root, "bing.1") if method == "session/prompt" else None
        run = self.run_task()["textExecution"]
        self.assertEqual(run["status"], "reconciliation_required")
        self.assertEqual(run["reconciliationReason"], "authority_changed")
        self.assertNotIn("outputDigest", run)
        rec = json.loads((self.root / "resource-receipts" / (run["invocation"] + ".json")).read_text())
        self.assertEqual(rec["state"], "completed")
        self.assertEqual(len(self.prompts()), 1)
        with self.assertRaises(BlockedError):
            self.run_task()

    def test_revocation_after_crash_before_recovery_does_not_commit(self):
        with patch.object(ChannelTasks, "apply_text_receipt", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.run_task()
        revoke_restore(self.root, "bing.1")
        self.assertEqual(self.run_task()["textExecution"]["status"], "reconciliation_required")
        self.assertEqual(len(self.prompts()), 1)

    def test_stale_guard_or_manual_recovery_cannot_replace_enrollment(self):
        def old():
            return True

        old.receipt_scope = "first"
        with patch.object(ChannelTasks, "apply_text_receipt", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.run_task(authorization_guard=old)
        old.receipt_scope = "replacement"
        self.assertEqual(self.run_task(authorization_guard=old)["textExecution"]["status"], "reconciliation_required")
        self.assertEqual(len(self.prompts()), 1)

    def test_enrollment_revoked_while_waiting_for_commit_lock(self):
        active = True
        original = mr.lock

        @contextlib.contextmanager
        def delayed(path, *args, **kwargs):
            nonlocal active
            if path.name == ".organization.lock" and self.prompts():
                active = False
            with original(path, *args, **kwargs):
                yield

        with patch.object(mr, "lock", delayed):
            run = self.run_task(authorization_guard=lambda: active)["textExecution"]
        self.assertFalse(active)
        self.assertEqual(run["reconciliationReason"], "authority_changed")

    def test_reissue_during_last_task_check_prevents_send(self):
        original = ChannelTasks.text_authorized

        def reissue(store, *args):
            allowed = original(store, *args)
            revoke_restore(self.root, "bing.1")
            return allowed

        with patch.object(ChannelTasks, "text_authorized", reissue):
            self.assertEqual(self.run_task()["textExecution"]["status"], "resource_waiting")
        self.assertEqual(self.prompts(), [])

    def test_revocation_during_budget_wait_cannot_send(self):
        import spend_account
        from test_spend_account import policy
        spend_account.configure(self.root, policy(), expected_revision=0)
        original = spend_account.reserve

        def delayed(*args, **kwargs):
            result = original(*args, **kwargs)
            revoke_restore(self.root, "bing.1")
            return result

        with patch.object(spend_account, "reserve", side_effect=delayed):
            self.assertEqual(self.run_task()["textExecution"]["status"], "resource_waiting")
        self.assertEqual(self.prompts(), [])
        self.assertEqual(spend_account.status(self.root)["heldMicros"], 0)

    def test_guard_revoked_before_response(self):
        active = True

        def hook(method, _):
            nonlocal active
            if method == "session/prompt":
                active = False

        self.hook = hook
        row = self.run_task(authorization_guard=lambda: active)
        self.assertEqual(row["textExecution"]["reconciliationReason"], "authority_changed")
        self.assertEqual(len(self.prompts()), 1)


class ReviewGeneration(unittest.TestCase):
    setUp = review.GoalReviewTests.setUp
    factory = review.GoalReviewTests.factory
    task = review.GoalReviewTests.task
    prompts = review.GoalReviewTests.prompts
    tick = review.GoalReviewTests.tick
    auto = review.GoalReviewTests.auto

    def test_reviewer_revoked_during_approval(self):
        self.tick()
        self.hook = lambda source, method: revoke_restore(self.root, "menxia.1") if method == "session/prompt" else None
        self.assertEqual(self.auto()["state"], "reconciliation_required")
        self.assertNotIn("review", self.task()["textExecution"])
        self.assertEqual(len(self.prompts()), 2)

    def test_reviewer_revoked_in_recovery_window(self):
        self.tick()
        with patch.object(ChannelTasks, "record_text_review", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.auto()
        revoke_restore(self.root, "menxia.1")
        self.assertEqual(self.auto()["state"], "reconciliation_required")
        self.assertNotIn("review", self.task()["textExecution"])
        self.assertEqual(len(self.prompts()), 2)

    def _tamper(self, reviewer):
        self.tick()
        self.auto()
        task = self.task()
        run = task["textExecution"]
        key = (run["autoReview"] if reviewer else run)["invocation"]
        path = self.root / "resource-receipts" / (key + ".json")
        receipt = json.loads(path.read_text())
        receipt["output"] += " "
        mr.atomic_json(path, receipt)
        with self.assertRaises(BlockedError):
            tt.finalize_task(self.db, self.root, task["id"], expected_revision=task["revision"])
        self.assertIsNone(self.task()["result"])
        self.assertEqual(len(self.prompts()), 2)

    def test_swapped_fingerprint_blocks_finalization(self):
        self.tick()
        self.auto()
        task = self.task()
        key = task["textExecution"]["invocation"]
        path = self.root / "resource-receipts" / (key + ".json")
        mr.atomic_json(path, dict(json.loads(path.read_text()), fingerprint="wrong"))
        self.assertEqual(self.tick()["actions"][0]["state"], "requires_recheck")
        self.assertIsNone(self.task()["result"])

    def test_bad_review_shape_blocks_only_this_result(self):
        self.tick()
        self.auto()
        key = self.task()["textExecution"]["autoReview"]["invocation"]
        mr.atomic_json(self.root / "resource-receipts" / (key + ".json"), [])
        self.assertEqual(self.tick()["actions"][0]["state"], "requires_recheck")
        self.assertIsNone(self.task()["result"])

    def test_automatic_approval_must_still_be_valid_at_delivery(self):
        self.tick()
        self.auto()
        with patch("time.time", return_value=time.time() + 4000):
            self.assertEqual(self.tick()["actions"][0]["state"], "requires_recheck")
        revoke_restore(self.root, "menxia.1")
        self.assertEqual(self.tick()["actions"][0]["state"], "requires_recheck")
        self.assertIsNone(self.task()["result"])

    def test_one_character_change_to_review_invalidates_finalization(self):
        self._tamper(True)

    def test_one_character_change_to_output_invalidates_finalization(self):
        self._tamper(False)


class PlanGeneration(unittest.TestCase):
    setUp = planner.GoalPlannerTests.setUp
    factory = planner.GoalPlannerTests.factory
    prompts = planner.GoalPlannerTests.prompts
    plan = planner.GoalPlannerTests.plan

    def test_revocation_before_proposal_cas(self):
        import goal_planner
        ready = self.plan()
        real = goal_planner.eligible

        def delayed(*args, **kwargs):
            revoke_restore(self.root, "bing.1")
            return real(*args, **kwargs)

        with patch.object(goal_planner, "eligible", side_effect=delayed), self.assertRaises(BlockedError):
            goal_planner.apply(self.db, self.root, self.envelope["requestId"], ready["proposalDigest"])
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])

    def test_late_proposal_after_route_change_is_stale(self):
        self.hook = lambda method: revoke_restore(self.root, "muse.1") if method == "session/prompt" else None
        self.assertEqual(self.plan()["state"], "stale_proposal")
        self.assertEqual(self.plan()["state"], "stale_proposal")
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])
