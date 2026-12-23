"""Read historical flat receipts without relaxing detailed admission."""
import json
import unittest

import accepted_cost
from channel_tasks import ChannelTasks
import spend_account as account
import spend_intent
import step_proof
import test_accepted_cost as costs
import test_goal_review
import test_manual_cost_proof as manual
from test_spend_stages import book


class ReceiptScope(unittest.TestCase):
    def setUp(self):
        self.fixture = manual.CostProof()
        self.addCleanup(self.fixture.doCleanups)

    def configure(self, case, revision):
        key = account.scope(case.db, case.contract)
        policy = book(key, groups=[dict(key="work", steps=["a", "b"], capMicros=40)])
        account.configure(case.root, policy, expected_revision=revision)
        return key

    def test_flat_settled_steps_remain_signable_after_policy_edits(self):
        for fixed in (False, True):
            with self.subTest(fixed=fixed):
                case = self.fixture.single(fixed)
                self.fixture.enable(case, 2)
                case.tick()
                case.approve("a")
                self.assertEqual(case.tick()["phase"], "waiting_user_acceptance")
                costs.settle(case.root)
                key = self.configure(case, 1)
                self.configure(case, 2)
                report = case.tick()
                self.assertEqual(report["phase"], "waiting_user_acceptance")
                row = ChannelTasks(case.db).accept_goal(case.id, expected_revision=report["revision"],
                                                         evidence="verified test", data_dir=case.root)
                self.assertEqual(row["state"], "completed")
                self.assertEqual(accepted_cost.report(costs.config(case), "CNY")["settledMicros"], "3")
                with account._connection(case.root) as db:
                    self.assertEqual(accepted_cost._detailed_scopes(db, [key]), {key: 2})
                self.assertEqual(len(case.prompts()), 1)

    def test_switch_after_review_send_preserves_receipt_but_blocks_next_step(self):
        case = self.fixture.fixture(test_goal_review.GoalReviewTests)
        self.fixture.enable(case, 2)
        case.tick()

        def change(source, method):
            if method == "session/prompt":
                self.configure(case, 1)

        case.hook = change
        case.tick()
        case.hook = None
        case.tick()
        self.assertTrue(step_proof.current(ChannelTasks(case.db), case.root, [case.task()]))
        case.tick()
        self.assertEqual(len(case.prompts()), 2)
        self.assertNotIn("textExecution", case.task("b"))
        self.assertEqual(account.status(case.root)["heldMicros"], 20)
        key = account.scope(case.db, case.contract)
        path = account.stages.Allocation(key, "construction", "b")
        hold, reason = account.reserve(case.root, dict(sourceId="oc", model="oc/model"),
                                       dict(funding="free"), "new", "1" * 64, path)
        self.assertEqual((hold, reason), (None, "budget_unavailable"))

    def test_detailed_charge_stays_strict_even_after_reconfiguration(self):
        case = self.fixture.single(False)
        key = self.configure(case, 0)
        case.tick()
        run = case.task("a")["textExecution"]
        receipt = accepted_cost._receipt(case.root, run["invocation"])
        self.configure(case, 1)
        correct = account.stages.Allocation(key, "construction", "a")
        self.assertIs(spend_intent.replay(case.root, receipt, correct), receipt)
        for wrong in (key, account.stages.Allocation(key, "construction", "b"),
                      account.stages.Allocation(key, "review", "a")):
            self.assertEqual(spend_intent.replay(case.root, receipt, wrong)["state"], "needs_review")
        with account._connection(case.root, write=True) as db:
            db.execute("UPDATE charges SET step=NULL,stage=NULL")
        self.assertEqual(spend_intent.replay(case.root, receipt, correct)["state"], "needs_review")
        with account._connection(case.root, write=True) as db:
            # Even identical malformed records in both temporary files cannot
            # serve as pre-policy evidence from the first detailed revision.
            db.execute("UPDATE witness.events SET step=NULL,stage=NULL")
            self.assertTrue(account.reconciled(db, account._balance(db)))
        self.assertEqual(spend_intent.replay(case.root, receipt, correct)["state"], "needs_review")
        with account._connection(case.root, write=True) as db:
            rules = json.loads(db.execute("SELECT rules FROM requests").fetchone()[0])
            rules.pop("detailedSince")
            db.execute("UPDATE requests SET rules=?", (json.dumps(rules),))
        self.configure(case, 2)
        self.assertEqual(spend_intent.replay(case.root, receipt, correct)["state"], "needs_review")
