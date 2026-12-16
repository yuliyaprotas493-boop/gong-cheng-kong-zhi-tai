import json
import time
import unittest
from unittest.mock import patch

import goal_runner as gr
import goal_review as review
import model_resources as mr
import task_text as tt
from channel_tasks import ChannelTasks, BlockedError
from channels import goal_contract as gc
import test_goal_review as base


class GoalRepairTests(unittest.TestCase):
    setUp = base.GoalReviewTests.setUp
    factory = base.GoalReviewTests.factory
    task = base.GoalReviewTests.task
    prompts = base.GoalReviewTests.prompts

    def tick(self, limit=1, repair=1, auto=True):
        return gr.tick(self.db, self.root, self.id, limit=limit, factory=self.factory,
                       auto_review=auto, repair_limit=repair)

    def reject(self, conditional=False):
        self.tick()
        self.verdict = json.dumps({"decision": "conditional" if conditional else "reject", "evidence": "Missing proof", "conditions": ["provide proof"] if conditional else []})
        self.tick()
        return self.task()

    def prepare(self):
        return review.prepare_repair(self.db, self.root, self.ids["a"], expected_revision=self.task()["revision"], limit=1)

    def test_repair_then_review_and_release_dependency(self):
        rejected = self.reject(True)
        old = rejected["textExecution"]
        self.assertEqual(rejected["state"], "paused")
        self.assertEqual(self.task("b")["state"], "queued")
        self.assertEqual(self.tick()["actions"][0]["action"], "prepare_repair")
        self.assertEqual(self.task()["state"], "queued")
        self.assertNotIn("textExecution", self.task())
        self.assertEqual(self.task()["textAttemptHistory"][0]["execution"], old)
        self.assertEqual(len(self.prompts()), 2)
        self.verdict = json.dumps({"decision":"approve", "evidence":"corrected", "conditions":[]})
        self.tick()
        new = self.task()["textExecution"]
        self.assertNotEqual(new["invocation"], old["invocation"])
        prompt = self.prompts()[-1][1]
        self.assertEqual(prompt["repair"]["previousOutput"], "reply")
        self.assertEqual(prompt["repair"]["review"]["conditions"], ["provide proof"])
        self.assertEqual(prompt["goal"]["originalInput"], self.contract["originalInput"])
        self.tick(); self.tick()
        self.assertEqual(self.task()["state"], "completed")
        self.tick(); self.tick(); self.tick()
        self.assertEqual(gr.status(self.db, self.id)["phase"], "waiting_user_acceptance")
        self.assertEqual(gr.status(self.db, self.id)["dispatchCount"], 3)
        self.assertEqual([s for s,_ in self.prompts()], ["oc","cx","oc","cx","oc","cx"])
        self.assertNotIn("textAttemptHistory", json.dumps(ChannelTasks(self.db).export_console()))

    def test_default_off_does_not_repair(self):
        self.reject()
        self.assertEqual(self.tick(repair=0)["actions"], [])
        self.assertEqual(len(self.prompts()),2)
        with self.assertRaises(ValueError):
            self.tick(auto=False)

    def test_repair_cap_not_reset_after_restart(self):
        self.reject()
        self.tick(); self.tick(); self.tick()
        row = self.task()
        self.assertEqual(len(row["textAttemptHistory"]),1)
        self.assertEqual(row["state"],"paused")
        self.assertEqual(self.tick()["actions"],[])
        self.assertEqual(len(self.prompts()),4)

    def test_explicit_pause_after_rejection_disables_repair(self):
        self.reject()
        ChannelTasks(self.db).pause(self.ids["a"])
        self.assertEqual(self.tick()["actions"],[])
        with self.assertRaises(BlockedError):
            self.prepare()
        self.assertEqual(len(self.prompts()),2)

    def test_open_approval_and_root_pause_block_repair(self):
        self.reject()
        ChannelTasks(self.db).add_attention("approval", "new decision", task_id=self.ids["a"])
        self.assertEqual(self.tick()["actions"],[])
        ChannelTasks(self.db).pause(self.id)
        self.assertEqual(self.tick()["phase"],"paused")
        self.assertEqual(len(self.prompts()),2)

    def test_manual_rejection_requires_manual_decision(self):
        self.tick()
        task=self.task()
        tt.review_task(self.db,self.root,task["id"],reviewer="menxia.1",output_digest=task["textExecution"]["outputDigest"],approved=False,evidence="manual reject",expected_revision=task["revision"])
        self.assertEqual(self.tick()["actions"],[])
        self.assertEqual(len(self.prompts()),1)

    def test_changed_review_receipt_blocks_repair(self):
        row=self.reject()
        p=self.root/"resource-receipts"/(row["textExecution"]["autoReview"]["invocation"]+".json")
        receipt=json.loads(p.read_text())
        receipt["output"]=json.dumps({"decision":"reject","evidence":"changed","conditions":[]})
        mr.atomic_json(p,receipt)
        with self.assertRaises(BlockedError):
            self.prepare()
        self.assertEqual(self.task(),row)

    def test_missing_original_receipt_blocks_repair(self):
        row=self.reject()
        (self.root/"resource-receipts"/(row["textExecution"]["invocation"]+".json")).unlink()
        with self.assertRaises(FileNotFoundError):
            self.prepare()
        self.assertEqual(self.task(),row)

    def test_remaining_dispatch_budget_reserved_for_downstream(self):
        # Consume two preflight dispatches before the first output.
        self.behaviors={"oc":{"preflight":{"code":429}}}
        self.tick()
        for p in (self.root/"resource-pools").glob("*.json"): p.unlink()
        with patch("time.time",return_value=self.task()["textExecution"]["retryAfter"]+1): self.tick()
        for p in (self.root/"resource-pools").glob("*.json"): p.unlink()
        self.behaviors={}
        with patch("time.time",return_value=self.task()["textExecution"]["retryAfter"]+1): self.tick()
        self.verdict=json.dumps({"decision":"reject","evidence":"bad","conditions":[]})
        self.tick()
        self.assertEqual(gr.status(self.db,self.id)["dispatchCount"],3)
        self.assertEqual(self.task()["state"],"paused")
        self.assertFalse(gr.status(self.db,self.id)["steps"][0]["repairEligible"])
        self.assertEqual(self.tick()["actions"],[])

    def test_deadline_or_unknown_result_cannot_repair(self):
        self.reject()
        with patch("time.time",return_value=self.contract["expiresAt"]+1):
            self.assertEqual(self.tick()["actions"],[])
            with self.assertRaises(BlockedError): self.prepare()
        self.tick()
        self.behaviors={"oc":{"raise_after_prompt":True}}
        self.tick()
        self.assertEqual(self.task()["textExecution"]["status"],"reconciliation_required")
        self.assertEqual(self.tick()["actions"],[])
        self.assertEqual(len(self.prompts()),3)

    def test_prepared_repair_cannot_be_retired_or_rewritten_by_replan(self):
        self.reject()
        self.prepare()
        store=ChannelTasks(self.db)
        row=store.get_task(self.id)
        steps=[dict(s) for s in self.contract["steps"]]
        steps[0]["instruction"]="new unauthorized input"
        with self.assertRaises(BlockedError):
            store.revise_goal_plan(self.id,steps=steps,expected_snapshot=gc.plan_snapshot(store,row),evidence="test")
        self.assertEqual(len(self.task()["textAttemptHistory"]),1)


if __name__ == "__main__":
    unittest.main()
