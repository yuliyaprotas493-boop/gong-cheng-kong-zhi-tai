"""Exercise production intent gates with local ledgers and simulated clients."""
import unittest

import delegated_goal
import goal_wakeup
import intent_entry
import spend_account
import test_decision_host as mobile
import test_goal_planner as planner
import test_goal_runner as runner
from channel_tasks import BlockedError, ChannelTasks


class MobileIntent(unittest.TestCase):
    setUp = mobile.Chain.setUp
    intake = mobile.Chain.intake
    factory = mobile.Chain.factory
    prompts = mobile.Chain.prompts

    def test_matching_execute_mandate_cannot_override_retraction(self):
        self.envelope["originalInput"] = "把首页改了，算了，先等我确认"
        self.rule["envelope"] = intent_entry.digest(self.envelope)
        before = self.db.read_bytes()
        for command in ("plan", "commission", "activate " + intent_entry.digest(self.spec)):
            self.assertEqual(self.intake(command)["state"], "needs_decision")
        result = delegated_goal.commission(self.path, "work", self.envelope,
                                          current=lambda: self.rule, factory=self.factory)
        self.assertEqual(result["state"], "needs_decision")
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(self.clients)
        self.assertFalse(goal_wakeup.read_config(self.path)["goals"])
        self.assertEqual(spend_account.status(self.root)["heldMicros"], 0)

    def test_advice_does_not_need_execution(self):
        self.spec["mode"] = "suggest"
        self.envelope["originalInput"] = "先给我两个方案，别执行"
        self.rule["envelope"] = intent_entry.digest(self.envelope)
        self.assertEqual(self.intake()["state"], "advice_only")
        self.assertFalse(self.clients)


class FixedIntent(unittest.TestCase):
    setUp = runner.GoalRunnerTests.setUp

    def test_grant_does_not_override_conditional_input(self):
        self.contract["originalInput"] = "等我确认后再执行"
        grant = intent_entry.Grant("甲", "研究", str(self.db.resolve()), "work",
                                   intent_entry.digest(self.contract), 1, int(self.contract["expiresAt"]) + 1)
        decision, root = intent_entry.submit(self.db, "work", self.contract, subject="甲",
                                              project="研究", mode="execute", generation=1, grant=grant)
        self.assertFalse(decision["action_allowed"])
        self.assertEqual(decision["stop_reason"], "confirmation_required")
        self.assertIsNone(root)
        self.assertFalse(ChannelTasks(self.db).list_tasks())


class PlanIntent(unittest.TestCase):
    setUp = planner.GoalPlannerTests.setUp
    factory = planner.GoalPlannerTests.factory
    plan = planner.GoalPlannerTests.plan

    def test_direct_planning_and_older_proposals_recheck_text(self):
        before = self.db.read_bytes()
        self.envelope["originalInput"] = "请先 别 执行"
        with self.assertRaisesRegex(BlockedError, "intent"):
            self.plan()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(self.clients)
        with self.assertRaisesRegex(BlockedError, "intent"):
            delegated_goal.authorize_apply({}, None, None, None, self.envelope)
