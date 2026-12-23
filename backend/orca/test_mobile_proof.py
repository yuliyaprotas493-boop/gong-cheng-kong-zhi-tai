"""Mobile engineering delivery checks over temporary ledgers and fake model receipts."""
import hashlib
import json
import unittest
from unittest.mock import patch

import engineering_delivery
import engineering_patch
import goal_web
from channel_tasks import ChannelTasks
import test_fixed_signoff as signed
import test_goal_review as review


class Delivery(unittest.TestCase):
    command = signed.SignedViews.command
    enroll = signed.SignedViews.enroll

    def setUp(self):
        case = self.case = review.GoalReviewTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.enroll(case, case.id)
        for _ in range(3):
            case.tick()
        task = case.task("a")
        root = ChannelTasks(case.db).get_task(case.id)
        run = task["textExecution"]
        self.receipts = [case.root / "resource-receipts" / (m["invocation"] + ".json")
                         for m in (run, run["autoReview"])]
        destination = case.root / "delivery"
        candidate = destination / "patch" / "candidate.patch"
        candidate.parent.mkdir(parents=True)
        candidate.write_text("+synthetic reviewed content")
        config = json.loads(self.path.read_text())
        policy = dict(taskId=task["id"], planDigest=root["goalContract"]["digest"],
                      baseCommit="c"*40, repo=str(case.root), destination=str(destination), allowedPaths=["a.txt"])
        config["goals"][0]["engineering"] = policy
        self.path.write_text(json.dumps(config))
        # Only the Git verification report is synthetic. Use the real record CAS.
        report = dict(schema="console-engineering-delivery/v1", baseCommit=policy["baseCommit"],
                      outputDigest=run["outputDigest"], patchSha256=hashlib.sha256(candidate.read_bytes()).hexdigest(),
                      filesVerified=1, patchApplyVerified=True, projectTestsVerified=False, published=False,
                      evidence=dict(goalId=case.id, taskId=task["id"], taskRevision=task["revision"],
                                    planDigest=policy["planDigest"], invocation=run["invocation"]))
        self.delivery = hashlib.sha256(json.dumps(report, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        engineering_delivery.record(case.db, task["id"], task["revision"],
                                    dict(report, deliveryId=self.delivery, _rootRevision=root["revision"]), lambda: True)

    def check(self):
        self.assertEqual(self.command("results")["deliveryId"], self.delivery)
        self.assertEqual(self.command("diff")["diff"], "+synthetic reviewed content")
        for receipt in self.receipts:
            saved = receipt.read_bytes()
            receipt.write_text(json.dumps(dict(json.loads(saved), output="changed")))
            results = self.command("results")
            self.assertIs(results["verified"], False)
            self.assertEqual(results["results"], [])
            self.assertNotIn("deliveryId", results)
            self.assertNotIn("deliveries", results)
            for command in ("diff", "diff " + self.delivery):
                with self.assertRaisesRegex(ValueError, "independent evidence required"):
                    self.command(command)
            for action in ("bundle", "draft", "worktree"):
                with self.assertRaisesRegex(ValueError, "independent evidence required"):
                    goal_web.dispatch(self.path, None, dict(id=self.gid, action=action,
                                      delivery=self.delivery, operation="create"))
            receipt.write_bytes(saved)
            self.assertEqual(self.command("diff " + self.delivery)["deliveryId"], self.delivery)

    def test_partial_then_ready_then_signed(self):
        self.check()
        for _ in range(3):
            self.case.tick()
        self.check()
        self.command("accept " + self.command("results")["token"] + " local")
        self.assertEqual(self.command("status")["phase"], "user_accepted")
        self.check()

    def test_change_during_patch_read(self):
        original = engineering_patch.read_regular
        def change(*args):
            content = original(*args)
            receipt = self.receipts[1]
            receipt.write_text(json.dumps(dict(json.loads(receipt.read_text()), output="changed")))
            return content
        with patch.object(engineering_patch, "read_regular", side_effect=change):
            with self.assertRaisesRegex(ValueError, "independent evidence required"):
                self.command("diff")
