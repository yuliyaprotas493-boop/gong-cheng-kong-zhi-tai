"""Legacy generation boundaries. scripts/check_organization_upgrade.py uses the real historical writer."""
import json
import unittest
from unittest.mock import patch

import goal_runner
import goal_wakeup
import organization_upgrade
import test_goal_review as fixture
from channel_tasks import BlockedError, ChannelTasks


class GuardTests(unittest.TestCase):
    setUp = fixture.GoalReviewTests.setUp
    task = fixture.GoalReviewTests.task
    factory = fixture.GoalReviewTests.factory
    prompts = fixture.GoalReviewTests.prompts
    tick = fixture.GoalReviewTests.tick

    def check(self, guard=None):
        store = ChannelTasks(self.db)
        goal = store.get_task(self.id)["goalContract"]
        with patch.object(organization_upgrade, "legacy", return_value=True):
            organization_upgrade.require_access(store, self.root, goal, guard)

    def test_manual_generation_cannot_be_used_as_automatic(self):
        self.tick()
        self.check()
        def guard():
            return True
        guard.receipt_scope = "manual"
        with self.assertRaises(BlockedError):
            self.check(guard)
        self.assertEqual(len(self.prompts()), 1)

    def test_manual_resource_replacement_requires_review(self):
        self.tick()
        config = self.root/"organization.json"
        config.write_bytes(config.read_bytes())
        with self.assertRaises(BlockedError):
            self.check()

    def test_organization_deadline_without_enrollment_does_not_prove_identity(self):
        goal_runner.tick(self.db, self.root, self.id, factory=self.factory, organized=True, limit=1)
        with self.assertRaises(BlockedError):
            self.check()

    def test_legacy_row_keeps_cost_strict_during_review(self):
        path = self.root/"wake.json"
        root = ChannelTasks(self.db).get_task(self.id)
        row = dict(id=self.id, authorizationDigest=goal_wakeup.authorization_digest(self.db, root),
                   autoReview=True, repairLimit=0, acceptedCostMicros=10)
        config = dict(version=1, db=str(self.db), dataDir=str(self.root), organization=True, goals=[row])
        path.write_text(json.dumps(config))
        original = goal_runner.tick
        def step(*args, **kwargs):
            return original(*args, **kwargs, factory=self.factory)
        with patch.object(organization_upgrade, "legacy", return_value=True), patch.object(
                goal_runner, "tick", side_effect=step):
            self.assertEqual(goal_wakeup.cycle(path)["state"], "action_processed")
            def change(source, method):
                if method == "session/new":
                    row["acceptedCostMicros"] += 1
                    path.write_text(json.dumps(config))
            self.hook = change
            goal_wakeup.cycle(path)
        self.assertEqual(len(self.prompts()), 1)
        self.assertNotEqual(self.task()["textExecution"]["status"], "review_recorded")
