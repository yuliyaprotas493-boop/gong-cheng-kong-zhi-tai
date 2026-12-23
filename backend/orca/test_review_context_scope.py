"""Reviewers receive only the intersection of their access and the author's."""
import hashlib
import json
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks, BlockedError
from channels import goal_contract as gc
import goal_review as review
import review_execution as execution
import test_goal_repair as fixture
import test_goal_review as base


class Context(unittest.TestCase):
    factory = base.GoalReviewTests.factory
    task = base.GoalReviewTests.task
    prompts = base.GoalReviewTests.prompts
    auto = base.GoalReviewTests.auto
    tick = fixture.GoalRepairTests.tick

    def setUp(self):
        base.GoalReviewTests.setUp(self)
        files = {"shared/public.txt": "public", "bing/department.txt": "private department",
                 "bing.1/self.txt": "private author", "bing.2/other.txt": "private sibling",
                 "menxia.1/hidden.txt": "reviewer only"}
        contract = dict(self.contract, requestId="scoped", contextFiles=files)
        row = ChannelTasks(self.db).create_goal("work", contract)
        self.id, self.ids = row["id"], row["goalContract"]["stepIds"]

    def test_construction_repair_and_review(self):
        approved = self.verdict
        self.verdict = json.dumps(dict(decision="reject", evidence="correct", conditions=[]))
        self.tick()
        self.tick()
        self.assertEqual(self.tick()["actions"][0]["action"], "prepare_repair")
        self.verdict = approved
        self.tick()
        self.tick()
        self.tick()
        self.assertEqual(self.task()["state"], "completed")
        prompts = self.prompts()
        self.assertEqual([s for s, _ in prompts], ["oc", "cx", "oc", "cx"])
        for source, prompt in prompts:
            original = prompt if source == "oc" else prompt["originalTask"]
            files = original["goal"]["contextFiles"]
            self.assertEqual(set(files), {"shared/public.txt", "bing/department.txt", "bing.1/self.txt"}
                             if source == "oc" else {"shared/public.txt"})
            self.assertNotIn("private sibling", str(prompt))
            self.assertNotIn("reviewer only", str(prompt))
            if source == "cx":
                self.assertNotIn("private", str(prompt))
        self.assertEqual(prompts[-1][1]["originalTask"]["repair"]["attempt"], 2)
        current = ChannelTasks(self.db).text_input(self.ids["a"])
        self.assertEqual(hashlib.sha256(current.encode()).hexdigest(), self.task()["textExecution"]["inputDigest"])

    def test_same_department_and_alternate_review_seat(self):
        files = {"xing/brief.txt": "department", "xing.2/self.txt": "restricted"}
        author = json.dumps(dict(goal=dict(contextFiles=gc.scoped_files(files, "xing.2"))))
        for reviewer, action, expected in (("xing.1", "verify", {"xing/brief.txt": "department"}),
                                           ("menxia.1", "review", {})):
            marker = dict(contextVersion=1, reviewer=reviewer, action=action)
            prompt = execution.prompt_for(author, "output", dict(autoReview=marker, outputDigest="digest"))
            self.assertEqual(json.loads(prompt)["originalTask"]["goal"].get("contextFiles", {}), expected)
            self.assertNotIn("restricted", prompt)
        with self.assertRaises(BlockedError):
            execution.prompt_for(author, "output", dict(autoReview=dict(marker, reviewer="xing.2")))

    def test_legacy_claim_local_only(self):
        self.tick()
        with patch.object(ChannelTasks, "record_text_review", side_effect=RuntimeError("crash")):
            with self.assertRaisesRegex(RuntimeError, "crash"):
                self.auto()
        # Reconstruct the pre-scope wire fingerprint from this isolated fixture.
        store = ChannelTasks(self.db)
        task = self.task()
        run = task["textExecution"]
        marker = run["autoReview"]
        marker.pop("contextVersion")
        full = review._render_review(json.loads(store.text_input(task["id"])), "reply", run["outputDigest"])
        self.assertIn("private author", full)
        marker["promptDigest"] = hashlib.sha256(full.encode()).hexdigest()
        receipt = self.root / "resource-receipts" / (marker["invocation"] + ".json")
        rec = json.loads(receipt.read_text())
        rec["fingerprint"] = execution.fingerprint(marker, run["seat"], full, False)
        receipt.write_text(json.dumps(rec))
        execution.save_marker(store, task, marker)
        with patch.object(execution.mr, "run_bound", side_effect=AssertionError("legacy resend")):
            self.assertEqual(self.auto()["state"], "review_recorded")
            review.verify_model_review(ChannelTasks(self.db), self.root, self.task(), "reply")
        self.assertEqual(len(self.clients), 2)
        rec["fingerprint"] = "0"*64
        receipt.write_text(json.dumps(rec))
        with self.assertRaises(BlockedError):
            review.verify_model_review(ChannelTasks(self.db), self.root, self.task(), "reply")

    def test_reviewer_replacement_cannot_reuse_evidence(self):
        self.tick()
        self.tick()
        task = self.task()
        task["textExecution"]["autoReview"].update(reviewer="xing.1", action="verify")
        with self.assertRaises(BlockedError):
            review.verify_model_review(ChannelTasks(self.db), self.root, task, "reply")
