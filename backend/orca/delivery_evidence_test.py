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
                         criteria=[dict(criterion="reviewed", step="b", contains="reply")])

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
        check, = first["items"]["b"]["checks"]
        self.assertEqual(check["line"], 1)
        self.assertEqual(check["offset"], 0)
        for change in (dict(criterion="B"), dict(contains="wrong"), dict(step="unknown")):
            self.assertFalse(self.verify(criteria=[dict(self.args["criteria"][0], **change)])["ready"])
        self.assertFalse(self.verify(criteria=[])["ready"])

    def test_expired_local_acceptance(self):
        from unittest.mock import patch
        from channel_tasks import BlockedError
        store = ChannelTasks(self.db)
        with patch("time.time", return_value=self.goal["goalContract"]["contract"]["expiresAt"]):
            with self.assertRaisesRegex(BlockedError, "expired"):
                store.accept_goal(self.id, expected_revision=self.goal["revision"], evidence="expired")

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

    def test_unverified_agent_identity_on_either_receipt(self):
        run = self.task("a")["textExecution"]
        for marker in (run, run["autoReview"]):
            path = self.root / "resource-receipts" / (marker["invocation"] + ".json")
            original = path.read_text()
            record = json.loads(original)
            attempt = next(a for a in record["attempts"] if a.get("state") == "response_received")
            attempt.update(protocol="ag-ui", modelVerified=False)
            path.write_text(json.dumps(record))
            with self.subTest(seat=record["seat"]):
                self.assertFalse(self.verify()["ready"])
            path.write_text(original)

    def test_invalidated_ancestor(self):
        run = self.task("a")["textExecution"]
        receipt = self.root / "resource-receipts" / (run["invocation"] + ".json")
        receipt.write_text(json.dumps(dict(json.loads(receipt.read_text()), output="changed")))
        report = self.verify()
        self.assertFalse(report["ready"])
        self.assertFalse(report["items"]["a"]["verified"])
        self.assertEqual(report["items"]["b"]["reason"], "dependency_unverified")
