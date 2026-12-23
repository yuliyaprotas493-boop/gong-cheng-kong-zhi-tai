"""Detail, inbox and cursor must come from the same authorized snapshot."""
import json
import unittest
from unittest.mock import patch

import goal_web as web
import mobile_goal as mobile
import test_mobile_goal as fixtures
from channel_tasks import ChannelTasks


class MobileViews(unittest.TestCase):
    setUp = fixtures.MobileTests.setUp
    owner = fixtures.MobileTests.owner

    def enlarge(self):
        store = ChannelTasks(self.db)
        other = store.create_goal("work", {**self.contract, "requestId": "other"})
        store.add_attention("question", "foreign private text", task_id=other["id"])
        store.add_attention("approval", "our pending decision", task_id=self.ids["a"])
        for i in range(200):
            key = f"unrelated-{i}"
            store._data["tasks"][key] = dict(id=key, root=key, parent=None, channel_id="other",
                owner="worker", state="completed", revision=2, instruction="试" * 800)
        store.save()

    def detail(self):
        return web.dispatch(self.file, None, dict(action="detail", id=self.id))

    def test_large_history_and_hot_index_have_same_answers_as_full_reader(self):
        self.enlarge()
        commands = ["status", "inbox", "events", "sync 0", "sync", "events 999999"]
        with patch.object(ChannelTasks, "goal_view", side_effect=lambda db, _id: ChannelTasks(db)):
            expected = [self.owner(cmd) for cmd in commands]
            old = self.detail()
        with patch.object(ChannelTasks, "_load", side_effect=AssertionError("unexpected full fallback")):
            for _ in range(2):
                self.assertEqual([self.owner(cmd) for cmd in commands], expected)
                self.assertEqual(self.detail(), old)
        self.assertNotIn("foreign private text", json.dumps(old))
        self.assertEqual(len(old["inbox"]["items"]), 1)
        self.assertEqual(old["events"]["cursor"], expected[2]["latest"])
        self.assertGreater(old["events"]["cursor"], 0)

    def test_event_token_and_steps_cannot_cross_a_concurrent_publication(self):
        self.enlarge()
        first = self.detail()
        sync = mobile.owner_sync

        def publish(*args):
            result = sync(*args)
            ChannelTasks(self.db).cancel(self.id, expected_revision=first["status"]["revision"])
            return result

        with patch.object(mobile, "owner_sync", side_effect=publish):
            self.assertEqual(self.detail(), first)
        after = self.detail()
        self.assertEqual(after["status"]["phase"], "cancelled")
        self.assertTrue(all(t["state"] == "cancelled" for t in after["steps"]))
        self.assertNotEqual(after["handoffSnapshot"], first["handoffSnapshot"])
        self.assertGreater(after["events"]["cursor"], first["events"]["cursor"])
        self.assertEqual(after["inbox"]["items"], [])

    def test_revoked_during_sync_does_not_return_owner_detail(self):
        original = mobile._status

        def revoke(*args):
            result = original(*args)
            config = json.loads(self.file.read_text())
            config["goals"] = []
            self.file.write_text(json.dumps(config))
            return result

        with patch.object(mobile, "_status", side_effect=revoke), self.assertRaises(ValueError):
            self.detail()
