"""Interrupted independent reviews must settle without another model call."""
from contextlib import ExitStack
import json
import os
import unittest
from unittest.mock import patch

import test_review_wave as suite
import channel_tasks_window as window
from channel_tasks import ChannelTasks
import review_recovery


class ReviewRecoveryTests(unittest.TestCase):
    create = suite.ReviewWave.create
    tick = suite.ReviewWave.tick
    task = suite.ReviewWave.task
    factory = suite.ReviewWave.factory
    prompts = suite.ReviewWave.prompts
    advance = suite.ReviewWave.advance

    def setUp(self):
        self.enterContext(patch.dict(os.environ, CONSOLE_ACTIVE_LEDGER="1", CONSOLE_WAVE_LEDGER="1",
                                     BATCH_RUST_CHECK="1"))
        suite.ReviewWave.setUp(self)
        ChannelTasks(self.db).post_message("work", "x" * 270000)
        with patch.object(ChannelTasks, "record_text_review", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.advance()
        self.assertEqual(len(self.prompts()), 8)
        self.markers = {key: self.task(key)["textExecution"]["autoReview"] for key in self.ids}
        self.assertTrue(all(row["status"] == "claimed" for row in self.markers.values()))

    def receipt(self, key):
        return self.root / "resource-receipts" / (self.markers[key]["invocation"] + ".json")

    def modify(self, key, **updates):
        path = self.receipt(key)
        path.write_text(json.dumps({**json.loads(path.read_text()), **updates}))

    def recover(self, *, writes=1):
        with ExitStack() as stack:
            splice = stack.enter_context(patch.object(window, "splice", wraps=window.splice))
            for action in ("model_resources.run_bound", "elastic_schedule.guarded_call", "elastic_schedule.reserve",
                           "task_text.run_task", "channel_tasks_window.JsonSnapshot.read"):
                stack.enter_context(patch(action, side_effect=AssertionError(action)))
            report = self.advance()
            self.assertEqual(splice.call_count, writes)
        self.assertEqual(report["dispatchCount"], 4)
        self.assertEqual(len(self.prompts()), 8)
        self.assertEqual([a["action"] for a in report["actions"]], ["auto_review"] * 4)
        self.assertTrue(all(a["attempted"] is False for a in report["actions"]))
        return report

    def status(self, key):
        return self.task(key)["textExecution"]["autoReview"]["status"]

    def test_one_local_commit_and_separate_acceptance(self):
        before = {key: self.receipt(key).read_bytes() for key in self.ids}
        report = self.recover()
        self.assertEqual([s["state"] for s in report["steps"]], ["ready_finalize"]*4)
        self.assertEqual(before, {key: self.receipt(key).read_bytes() for key in self.ids})
        self.assertEqual(self.advance()["phase"], "waiting_user_acceptance")
        self.assertEqual(len(self.prompts()), 8)

    def test_missing_dead_peer_and_changed_identity_stay_unverified(self):
        self.receipt("s0").unlink()
        self.modify("s1", state="in_flight")
        self.modify("s2", fingerprint="different")
        result = self.recover()
        self.assertEqual([self.status(k) for k in ("s0", "s1", "s2")],
                         ["reconciliation_required", "reconciliation_required", "invalid_review"])
        self.assertEqual(result["steps"][3]["state"], "ready_finalize")
        self.advance()
        self.assertEqual(len(self.prompts()), 8)

    def test_waiting_is_only_retryable_with_verified_unsent_evidence(self):
        for key in ("s0", "s1", "s2"):
            path = self.receipt(key)
            data = json.loads(path.read_text())
            del data["output"]
            path.write_text(json.dumps(data))
        self.modify("s0", state="resource_waiting", attempts=[])
        self.modify("s1", state="resource_waiting", attempts=[{"state": "uncertain"}])
        self.modify("s2", state="resource_waiting", attempts=[], fingerprint="changed")
        self.recover()
        self.assertEqual(self.status("s0"), "resource_waiting")
        self.assertEqual(self.status("s1"), "reconciliation_required")
        self.assertEqual(self.status("s2"), "reconciliation_required")

    def test_authorization_generation_changed_since_initial_claim(self):
        path = self.root / "organization.json"
        path.write_bytes(path.read_bytes())
        self.recover()
        self.assertEqual([self.status(k) for k in self.ids], ["reconciliation_required"] * 4)

    def test_concurrent_approval_does_not_invalidate_unrelated_review_evidence(self):
        original = review_recovery._read
        writer = ChannelTasks(self.db)
        def race(root, marker):
            receipt = original(root, marker)
            if marker == self.markers["s3"]:
                writer.add_attention("approval", "check", task_id=self.ids["s0"])
            return receipt
        with patch.object(review_recovery, "_read", race):
            report = self.recover()
        self.assertEqual(report["actions"][0]["state"], "requires_recheck")
        self.assertEqual(self.status("s0"), "claimed")
        self.assertEqual([s["state"] for s in report["steps"]][1:], ["ready_finalize"]*3)

    def test_large_bodies_split_without_extra_claims(self):
        with patch("receipt_recovery._RECOVERY_GROUP_BYTES", 1):
            report = self.recover(writes=4)
        self.assertEqual([s["state"] for s in report["steps"]], ["ready_finalize"] * 4)
