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

    def test_existing_preview_cannot_activate_after_owner_puts_request_on_hold(self):
        before = self.db.read_bytes()
        preview = self.intake("plan")
        self.assertEqual(preview["state"], "mandate_ready")
        old_command = "activate " + preview["digest"]
        self.envelope["originalInput"] = "先别做了，等我确认"
        # Same owner/project/request. The previous grant does not cover this input.
        with self.assertRaisesRegex(ValueError, "scope changed"):
            self.intake(old_command)
        self.rule["envelope"] = intent_entry.digest(self.envelope)
        with self.assertRaisesRegex(ValueError, "preview changed"):
            self.intake(old_command)
        # Even the new matching policy cannot turn a pending decision into a dispatch.
        for command in ("plan", "commission", "activate " + intent_entry.digest(self.spec)):
            self.assertEqual(self.intake(command)["state"], "needs_decision")
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.clients, [])
        self.assertFalse(goal_wakeup.read_config(self.path)["goals"])
        self.assertEqual(spend_account.status(self.root)["heldMicros"], 0)

    def test_recheck_spoken_limits_before_dispatch(self):
        before = self.db.read_bytes()
        for text in (
            "等我确认以后再执行", "先别发布，也别改首页", "帮我改首页，先别做这件事",
            "帮我检查登录功能是否正常，等我通知再做",
            "先把利弊各讲一次，等我选", "你看着办吧，具体要求后面再说",
            "将那个处理一下", "旧名单先不清理了吧", "一旦状态异常就暂停",
            "等我说可以后再执行",
            "只在我确认后执行",
            "请改首页，等我审批以后再执行",
            "帮我改首页，待批准后执行",
            "帮我改首页，先别做这个",
            "帮我改首页，等我确认完再执行",
        ):
            self.envelope["originalInput"] = text
            self.rule["envelope"] = intent_entry.digest(self.envelope)
            with self.subTest(text=text):
                self.assertEqual(self.intake()["state"], "needs_decision")
                self.assertEqual(self.db.read_bytes(), before)
                self.assertFalse(self.clients)
                self.assertEqual(spend_account.status(self.root)["heldMicros"], 0)

    def test_inspection_needs_matching_grant(self):
        self.envelope["originalInput"] = "请检查登录按钮是否有效"
        with self.assertRaisesRegex(ValueError, "scope changed"):
            self.intake()
        self.assertFalse(self.clients)
        self.rule["envelope"] = intent_entry.digest(self.envelope)
        self.assertEqual(self.intake()["state"], "enrolled")
        self.assertEqual(len(self.prompts()), 1)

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


class LanguageBoundaries(unittest.TestCase):
    def test_withdrawals_conditions_and_conflicts(self):
        from intent_constraints import execution_conflict
        for text in (
            "请检查登录按钮是否有效？", "先别发布也别改首页", "请检查是否执行",
            "等我同意之后再做", "帮我改首页，别干这件事", "先别发布，同时不要改首页",
            "改首页，算了", "写文案。先别做了", "做网站，改为做海报", "先执行，不，还是不要了",
            "撤回刚才的安排", "先把首页改完，之前的作废", "别执行，直接做",
            "帮我改首页但是不要改首页", "不要上线，直接上线", "先别\u200b执 行",
            "不要派发任务", "修复首页，别发布也别执行", "暂时不要花钱", "只给建议不要执行", "能不能改一下首页？",
            "先讨论一下", "请仅进行分析", "给我两个方案", "等我回复再执行",
            "如果预算足够，再执行", "只有评审通过，才开始开发", "先别执行，等确认",
            "等我确认后再改", "请先\n别\n执行", "修改首页，未获我批准不得动手",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(execution_conflict(text))

    def test_local_boundaries_product_names_and_conditional_stops(self):
        from intent_constraints import execution_conflict
        for text in (
            "帮我改首页但不要上线", "别动后端，修改首页", "改首页不要发布",
            "修复登录页，如果预算不够先停下", "请帮我开发一个建议反馈页面",
            "创建一个识别执行状态的程序", "给我做一个产品推荐系统", "取消按钮需要放在右侧",
            "改首页，不对外发布", "请直接开发", "这个嘛",
        ):
            with self.subTest(text=text):
                self.assertIsNone(execution_conflict(text))
