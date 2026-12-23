"""Material grants must still be live at the ledger boundary, including batch writes."""
import json
import time
import unittest

from channel_tasks import ChannelTasks
from intent_entry import Grant, digest, submit
from scoped_memory import Fact, Scope, ScopedMemory
import test_goal_runner as fixture
import task_text as tt


class MaterialLifecycle(unittest.TestCase):
    tick = fixture.GoalRunnerTests.tick
    factory = fixture.GoalRunnerTests.factory
    task = fixture.GoalRunnerTests.task
    approve = fixture.GoalRunnerTests.approve

    def setUp(self):
        fixture.GoalRunnerTests.setUp(self)
        expires = int(time.time()) + 600
        self.scope = Scope("甲", "研究", "zhongshu.1", "decision", 1)
        self.memory = ScopedMemory()
        self.memory.grant(self.scope, expires_at=expires)
        self.memory.put(self.scope, Fact("task", 1, "private", "request"))
        self.contract["expiresAt"] = expires
        grant = Grant("甲", "研究", str(self.db.resolve()), "work", digest(self.contract), 1, expires)
        _, root = submit(self.db, "work", self.contract, subject="甲", project="研究", mode="execute",
                         generation=1, grant=grant, materials=(self.memory, self.scope, ("task",)))
        self.id = root["id"]
        self.ids = root["goalContract"]["stepIds"]
        self.tick()

    def review(self, approved):
        task = self.task("a")
        return ChannelTasks(self.db).record_text_review(
            task["id"], reviewer="menxia.1", output_digest=task["textExecution"]["outputDigest"],
            approved=approved, evidence="offline", expected_revision=task["revision"])

    def test_withdraw_before_review(self):
        self.memory.withdraw(self.scope, "task")
        with self.assertRaisesRegex(ValueError, "material grant"):
            self.review(True)
        self.assertEqual(self.task("a")["textExecution"]["status"], "review_required")

    def test_revoke_before_finalization(self):
        task = self.approve("a")
        output = tt.read_output(self.root, task)
        self.memory.revoke(self.scope)
        with self.assertRaisesRegex(ValueError, "material grant"):
            ChannelTasks(self.db).finalize_text(task["id"], output, expected_revision=task["revision"])
        self.assertEqual(self.task("a")["textExecution"]["status"], "review_recorded")

    def test_correct_before_repair(self):
        task = self.review(False)
        output = tt.read_output(self.root, task)
        self.memory.put(self.scope, Fact("task", 2, "corrected", "request"))
        store = ChannelTasks(self.db)
        for repair in (store.prepare_manual_text_repair, store.prepare_text_repair):
            with self.assertRaisesRegex(ValueError, "material grant"):
                repair(task["id"], output=output, expected_revision=task["revision"], limit=1)
        self.assertEqual(self.task("a")["state"], "paused")

    def test_replaced_receipt_generation(self):
        task = self.task("a")
        path = self.root / "resource-receipts" / (task["textExecution"]["invocation"] + ".json")
        data = json.loads(path.read_text())
        data["dispatchGeneration"] = "0" * 64
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(tt.BlockedError, "receipt output"):
            self.approve("a")
