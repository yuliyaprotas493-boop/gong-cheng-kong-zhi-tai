"""A restored task ledger must account for calls on later plans and repairs."""
import json
import unittest

import goal_planner
import goal_replan_policy
import goal_review
import goal_runner
import task_text
import test_goal_repair
import test_goal_replan
import test_manual_cost_proof
from channel_tasks import BlockedError, ChannelTasks


class ReplanHistory(unittest.TestCase):
    def setUp(self):
        self.budget = test_manual_cost_proof.CostProof()
        self.addCleanup(self.budget.doCleanups)

    def start(self, budget=False):
        c = self.budget.fixture(test_goal_replan.ReplanTests)
        if budget:
            self.budget.enable(c, 2)
        a, b = c.contract["steps"]
        return c, [dict(a, key="c"), dict(b, dependsOn=["c"])]

    def interrupt(self, c, key):
        c.behavior = {"raise_after_prompt": True}
        c.tick()
        c.behavior = {}
        self.assertEqual(c.task(key)["textExecution"]["status"], "reconciliation_required")
        self.assertEqual(len(c.prompts()), 1)

    def test_restore_then_rename_cannot_reissue_uncertain_work(self):
        for budget in (False, True):
            with self.subTest(budget=budget):
                c, replacement = self.start(budget)
                before = c.db.read_bytes()
                self.interrupt(c, "a")
                c.db.write_bytes(before)
                with self.assertRaises(BlockedError):
                    c.revise(replacement)
                c.tick()
                self.assertEqual(len(c.prompts()), 1)
                self.assertEqual(c.db.read_bytes(), before)

    def test_restore_before_rename_cannot_resend_under_old_key(self):
        for budget in (False, True):
            with self.subTest(budget=budget):
                c, replacement = self.start(budget)
                before = c.db.read_bytes()
                c.revise(replacement)
                self.interrupt(c, "c")
                current = c.db.read_bytes()
                c.db.write_bytes(before)
                for _ in range(2):
                    c.tick()
                self.assertEqual(len(c.prompts()), 1)
                self.assertNotIn("textExecution", c.task("a"))
                c.db.write_bytes(current)
                c.tick()
                self.assertEqual(len(c.prompts()), 1)

    def propose(self, c, replacement):
        def guard(store, root, goal, children, pending):
            return goal_replan_policy.due(store, root, goal, children, 1,
                                          goal_runner.gc, pending=pending)

        c.output = json.dumps({"steps": replacement})
        return goal_planner.replan(c.db, c.root, c.id, goal_replan_policy.REASON,
                                   factory=c.factory, automatic_guard=guard)

    def test_restore_cancelled_dependency_cannot_trigger_another_proposal(self):
        c, replacement = self.start()
        ChannelTasks(c.db).cancel(c.ids["a"])
        before = c.db.read_bytes()
        c.revise(replacement)
        self.interrupt(c, "c")
        c.db.write_bytes(before)
        with self.assertRaises(BlockedError):
            self.propose(c, replacement)
        self.assertEqual(len(c.prompts()), 1)

    def test_unattempted_cancelled_dependency_can_be_replaced_and_accepted(self):
        c, replacement = self.start()
        ChannelTasks(c.db).cancel(c.ids["a"])
        proposal = self.propose(c, replacement)
        self.assertEqual(proposal["state"], "proposal_ready")
        revision = goal_planner.apply_replan(c.db, c.root, c.id, 1, proposal["proposalDigest"])
        self.assertEqual(revision["planRevision"], 2)
        c.output = "replacement result"
        for key in ("c", "b"):
            c.tick()
            c.approve(key)
            c.tick()
        self.assertEqual([p.get("instruction") for p in c.prompts()[1:]], ["A", "B"])
        self.assertEqual(self.accept(c)["state"], "completed")

    def accept(self, c):
        store = ChannelTasks(c.db)
        return store.accept_goal(c.id, expected_revision=store.get_task(c.id)["revision"],
                                 evidence="checked", data_dir=c.root)

    def decide(self, c, approved):
        row = c.task()
        task_text.review_task(c.db, c.root, row["id"], reviewer="menxia.1", approved=approved,
                              output_digest=row["textExecution"]["outputDigest"],
                              expected_revision=row["revision"], evidence="checked")

    def repair(self, c, uncertain):
        c.tick(auto=False)
        before = c.db.read_bytes()
        self.decide(c, False)
        row = c.task()
        goal_review.request_manual_repair(c.db, c.root, row["id"], limit=1,
                                          output_digest=row["textExecution"]["outputDigest"],
                                          expected_revision=row["revision"])
        if uncertain:
            c.behaviors = {"oc": {"raise_after_prompt": True}}
        c.tick(auto=False, manual_dispatch=True)
        c.behaviors = {}
        self.assertEqual(len(c.prompts()), 2)
        self.assertEqual(c.task()["textExecution"]["status"],
                         "reconciliation_required" if uncertain else "review_required")
        return before

    def test_restore_before_rejection_cannot_approve_original_after_uncertain_repair(self):
        for budget in (False, True):
            with self.subTest(budget=budget):
                c = self.budget.fixture(test_goal_repair.GoalRepairTests)
                if budget:
                    self.budget.enable(c, 3)
                before = self.repair(c, True)
                c.db.write_bytes(before)
                with self.assertRaises(BlockedError):
                    self.decide(c, True)
                c.tick()
                self.assertEqual(len(c.prompts()), 2)
                with self.assertRaises(BlockedError):
                    self.accept(c)

    def test_matching_repair_can_be_reviewed_and_accepted(self):
        c = self.budget.fixture(test_goal_repair.GoalRepairTests)
        self.budget.enable(c, 3)
        self.repair(c, False)
        self.decide(c, True)
        for _ in range(4):
            c.tick()
        self.assertEqual(self.accept(c)["state"], "completed")
        self.assertEqual([s for s, _ in c.prompts()], ["oc", "oc", "oc", "cx"])
