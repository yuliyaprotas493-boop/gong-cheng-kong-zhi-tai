"""Offline goal runner, isolated model simulators and synthetic family map."""
import json
from unittest import TestCase

from channel_tasks import ChannelTasks
from delivery_evidence import verify
import test_goal_review as fixture


class Evidence(TestCase):
    factory = fixture.GoalReviewTests.factory
    tick = fixture.GoalReviewTests.tick
    task = fixture.GoalReviewTests.task

    def setUp(self):
        fixture.GoalReviewTests.setUp(self)
        for _ in range(6):
            self.tick()
        self.goal = ChannelTasks(self.db).get_task(self.id)
        self.args = dict(plan_digest=self.goal["goalContract"]["digest"],
                         families={("oc", "OpenCode", "oc/model"): "a",
                                   ("cx", "Codex", "cx-model"): "b"},
                         criteria={"a": "A", "b": "B"})

    def verify(self, **changes):
        return verify(self.db, self.root, self.id, **(self.args | changes))

    def test_snapshot_does_not_accept_or_resend(self):
        before = self.db.read_bytes()
        first = self.verify()
        self.assertTrue(first["ready"])
        self.assertEqual(first["phase"], "waiting_user_acceptance")
        self.assertEqual(first, self.verify())
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(len(self.clients), 4)
        self.assertFalse(self.verify(plan_digest="0"*64)["ready"])
        self.assertFalse(self.verify(criteria={"a": "A"})["ready"])
        self.assertFalse(self.verify(criteria={"a": "A", "b": "unrelated"})["ready"])

    def test_family_requires_explicit_independence(self):
        self.assertFalse(self.verify(families={})["ready"])
        same = dict.fromkeys(self.args["families"], "same")
        self.assertFalse(self.verify(families=same)["ready"])

    def test_tampering_preserves_only_unaffected_items(self):
        run = self.task("b")["textExecution"]
        receipt = self.root / "resource-receipts" / (run["autoReview"]["invocation"] + ".json")
        receipt.write_text(json.dumps(dict(json.loads(receipt.read_text()), seat=run["seat"])))
        report = self.verify()
        self.assertFalse(report["ready"])
        self.assertTrue(report["items"]["a"]["verified"])
        self.assertFalse(report["items"]["b"]["verified"])

    def test_invalidated_ancestor(self):
        run = self.task("a")["textExecution"]
        receipt = self.root / "resource-receipts" / (run["invocation"] + ".json")
        receipt.write_text(json.dumps(dict(json.loads(receipt.read_text()), output="changed")))
        report = self.verify()
        self.assertFalse(report["ready"])
        self.assertFalse(report["items"]["a"]["verified"])
        self.assertEqual(report["items"]["b"]["reason"], "dependency_unverified")
