"""Real temporary task/account ledgers and CLI. All transports are local fakes."""
from contextlib import closing
from dataclasses import replace
import json
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from channel_tasks import BlockedError, ChannelTasks
import goal_runner
import intent_entry
import spend_account as account
import step_proof
import task_text
import test_goal_review
import test_goal_runner
import test_handoff_session
import test_spend_limits
from test_budgeted_elastic import prices


class CostProof(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def snapshot(self, case):
        backup = self.enterContext(closing(sqlite3.connect(":memory:")))
        with account._connection(case.root) as db:
            db.backup(backup)
        return backup

    def restore(self, case, backup):
        with closing(sqlite3.connect(case.root / account.ACCOUNT / "account.sqlite3")) as db:
            backup.backup(db)

    def enable(self, case, version=2):
        policy = prices(100, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        if version >= 2:
            item = dict(scope=account.scope(case.db, case.contract), capMicros=100)
            if version == 3:
                item["groups"] = [dict(key="all", steps=["a", "b"], capMicros=100)]
            policy["scopeLimits"] = dict(version=1, requests=[item])
        account.configure(case.root, policy, expected_revision=0)
        return self.snapshot(case)

    def single(self, fixed):
        case = self.fixture(test_goal_runner.GoalRunnerTests)
        case.contract["steps"] = case.contract["steps"][:1]
        if fixed:
            grant = intent_entry.Grant("owner", "p", str(case.db.resolve()), "work", intent_entry.digest(case.contract),
                                       1, int(case.contract["expiresAt"]) + 1)
            _, goal = intent_entry.submit(case.db, "work", case.contract, subject="owner", project="p",
                                          generation=1, mode="execute", grant=grant)
            case.id, case.ids = goal["id"], goal["goalContract"]["stepIds"]
        else:
            case.create()
        return case

    def test_cli_accept_requires_live_charge_even_after_operator_approval(self):
        for fixed, version in ((False, 1), (True, 2), (False, 3)):
            with self.subTest(fixed=fixed, version=version):
                c = self.single(fixed)
                old = self.enable(c, version)
                c.tick()
                c.approve("a")
                report = c.tick()
                self.assertEqual(report["phase"], "waiting_user_acceptance")
                current = self.snapshot(c)
                command = [sys.executable, "-B", goal_runner.__file__, "--db", str(c.db),
                           "--data-dir", str(c.root), "accept", c.id, "--expected-revision",
                           str(report["revision"]), "--user-evidence", "local test"]
                self.restore(c, old)
                self.assertEqual(c.tick()["phase"], "blocked")
                before = c.db.read_bytes()
                blocked = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(blocked.returncode, 1)
                self.assertIn("accepted step receipt or review changed", blocked.stderr)
                self.assertEqual(before, c.db.read_bytes())
                self.restore(c, current)
                self.assertEqual(json.loads(subprocess.check_output(command))["phase"], "user_accepted")
                self.assertEqual(len(c.prompts()), 1)

    def test_lost_charge_cannot_be_recovered_as_a_result(self):
        for fixed in (False, True):
            c = self.single(fixed)
            old = self.enable(c)
            with patch.object(task_text, "apply_receipt", side_effect=SystemExit), self.assertRaises(SystemExit):
                c.tick()
            run = c.task("a")["textExecution"]
            self.assertEqual(run["status"], "claimed")
            path = c.root / "resource-receipts" / (run["invocation"] + ".json")
            original = path.read_bytes()
            self.restore(c, old)
            c.tick()
            c.tick()
            self.assertEqual(c.task("a")["textExecution"]["status"], "reconciliation_required")
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(len(c.prompts()), 1)

    def test_manual_and_fixed_handoff_fail_before_target_then_resume_once(self):
        for fixed in (False, True):
            session = self.fixture(test_handoff_session.Session)
            c = session.src
            if fixed:
                c._fixed()
                goal = ChannelTasks(c.db).get_task(c.id)["goalContract"]
                c.contract, c.ids = goal["contract"], goal["stepIds"]
            old = self.enable(c)
            c.tick(limit=1)
            c.approve("a")
            c.tick(limit=1)
            proof = c.task("a")["textExecution"]["outputDigest"]
            session.grant = replace(session.grant, goal_id=c.id, step="b", evidence=(("a", proof),),
                                    snapshot=c.snapshot())
            session.write_grant()
            session.authorize()
            current = self.snapshot(c)
            self.restore(c, old)
            with self.assertRaises(BlockedError):
                step_proof.dependencies(c.db, c.root, ChannelTasks(c.db), c.task("b"))
            for _ in range(2):
                with self.assertRaisesRegex(PermissionError, "unverified source evidence"):
                    session.invoke()
            self.assertFalse(session.calls)
            self.assertEqual(account.status(session.root)["heldMicros"], 0)
            self.restore(c, current)
            result = session.invoke()
            self.assertEqual(result["state"], "review_required")
            self.assertEqual(session.invoke(), result)
            self.assertEqual(len(session.calls), 1)

    def test_model_review_charge_loss_blocks_adoption_and_dependency(self):
        c = self.fixture(test_goal_review.GoalReviewTests)
        self.enable(c, 3)
        c.tick()
        before_review = self.snapshot(c)
        c.tick()
        current = self.snapshot(c)
        self.restore(c, before_review)
        c.tick()
        self.assertEqual(c.task()["textExecution"]["status"], "review_recorded")
        self.restore(c, current)
        c.tick()
        self.assertTrue(step_proof.current(ChannelTasks(c.db), c.root, [c.task()]))
        self.restore(c, before_review)
        self.assertFalse(step_proof.current(ChannelTasks(c.db), c.root, [c.task()]))
        c.tick()
        self.assertEqual(len(c.prompts()), 2)

    def test_v2_record_uses_its_own_policy_after_another_scope_gains_groups(self):
        c = self.fixture(test_spend_limits.Limits)
        c.configure()
        a = account.stages.Allocation(c.a, "construction", "a")
        first = c.run_job(spend_scope=a)
        self.assertEqual(first["state"], "completed")
        groups = [dict(key="one", steps=["a", "b"], capMicros=300000)]
        c.configure(revision=1, scopeLimits=dict(version=1, requests=[
            dict(scope=c.a, capMicros=600000), dict(scope=c.b, capMicros=600000, groups=groups)]))
        self.assertEqual(first, c.run_job(spend_scope=a))
        self.assertEqual(first, c.run_job(spend_scope=c.a))
        self.assertEqual(c.run_job(spend_scope=c.b)["state"], "needs_review")
        b = account.stages.Allocation(c.b, "construction", "a")
        second = c.run_job("second", spend_scope=b)
        self.assertEqual(second["state"], "completed")
        for wrong in (c.b, account.stages.Allocation(c.b, "construction", "b"),
                      account.stages.Allocation(c.b, "review", "a")):
            self.assertEqual(c.run_job("second", spend_scope=wrong)["state"], "needs_review")
        self.assertEqual(c.run_job("second", spend_scope=b), second)
        self.assertEqual(len(c.prompts()), 2)

    def test_review_only_budget_lost_during_recovery(self):
        c = self.fixture(test_goal_review.GoalReviewTests)
        c.tick()  # Construction predates the account.
        old = self.enable(c, 3)
        with patch.object(ChannelTasks, "record_text_review", side_effect=SystemExit), self.assertRaises(SystemExit):
            c.auto()
        self.assertEqual(c.task()["textExecution"]["autoReview"]["status"], "claimed")
        self.restore(c, old)
        self.assertEqual(c.auto()["state"], "reconciliation_required")
        c.tick()
        self.assertEqual(len(c.prompts()), 2)
        self.assertNotIn("review", c.task()["textExecution"])

    def test_review_only_budget_lost_after_finalization(self):
        c = self.fixture(test_goal_review.GoalReviewTests)
        c.tick()
        old = self.enable(c)
        c.tick()
        c.tick()
        task = c.task()
        self.assertEqual(task_text.read_output(c.root, task), "reply")
        self.restore(c, old)
        with self.assertRaises(BlockedError):
            task_text.read_output(c.root, task)
        with self.assertRaises(BlockedError):
            step_proof.dependencies(c.db, c.root, ChannelTasks(c.db), c.task("b"))
        self.assertEqual(len(c.prompts()), 2)

    def test_ledger_copy_does_not_inherit_old_request_funds(self):
        c = self.single(False)
        self.enable(c)
        c.tick()
        c.approve("a")
        c.tick()
        copy = c.root / "different-ledger.json"
        copy.write_bytes(c.db.read_bytes())
        for db, verified in ((c.db, True), (copy, False)):
            store = ChannelTasks.goal_view(db, c.id)
            task = store.get_task(c.ids["a"])
            self.assertEqual(step_proof.current(store, c.root, [task]), verified)

    def test_record_changed_before_application_is_never_adopted(self):
        for funded in (False, True):
            with self.subTest(funded=funded):
                self.changed_before_adoption(funded)

    def changed_before_adoption(self, funded):
        c = self.single(False)
        if funded:
            self.enable(c)
        apply = task_text.apply_receipt

        def replace_file(db, task, receipt, **kwargs):
            path = c.root / "resource-receipts" / (receipt["invocation"] + ".json")
            path.write_text(json.dumps(dict(receipt, output="changed")))
            return apply(db, task, receipt, **kwargs)

        with patch.object(task_text, "apply_receipt", side_effect=replace_file):
            c.tick()
        self.assertEqual(c.task("a")["textExecution"]["status"], "reconciliation_required")
        c.tick()
        self.assertEqual(len(c.prompts()), 1)
