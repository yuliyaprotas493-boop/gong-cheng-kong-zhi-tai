"""Only local test accounts. All restores use an isolated SQLite backup."""
from contextlib import closing
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import spend_account as account
import test_spend_limits as shared


class History(unittest.TestCase):
    setUp = shared.Limits.setUp
    configure = shared.Limits.configure
    factory = shared.Limits.factory
    prompts = shared.Limits.prompts
    run_job = shared.Limits.run_job
    reserve = shared.Limits.reserve

    def snapshot(self):
        snap = self.enterContext(closing(sqlite3.connect(":memory:")))
        with account._connection(self.root) as db:
            db.backup(snap)
        return snap

    def restore(self, snap):
        with closing(sqlite3.connect(self.root / account.ACCOUNT / "account.sqlite3")) as db:
            snap.backup(db)

    def test_lost_completed_hold_does_not_fund_new_work(self):
        self.configure(cap=300000)
        old = self.snapshot()
        first = self.run_job("one", spend_scope=self.a)
        self.assertEqual(first["state"], "completed")
        self.assertEqual(self.run_job("two", spend_scope=self.a)["waitingReason"], "budget_exhausted")
        evidence = self.root / "resource-receipts" / "one.json"
        before = evidence.read_bytes()
        current = self.snapshot()
        self.restore(old)
        self.assertTrue(account.status(self.root)["reconciliationRequired"])
        self.assertEqual(account.status(self.root)["availableMicros"], 0)
        self.assertEqual(account.goal_usage(self.root, self.db, self.contract)["availableMicros"], "0")
        self.assertEqual(account.routing_snapshot(self.root, self.a)[0].available, 0)
        replay = self.run_job("one", spend_scope=self.a)
        self.assertEqual((replay["state"], replay["output"]), ("needs_review", ""))
        self.assertEqual(self.run_job("two", spend_scope=self.a)["waitingReason"], "budget_unavailable")
        self.assertEqual(self.reserve("three", self.a)[1], "budget_unavailable")
        with self.assertRaises(account.BudgetError):
            self.configure(revision=1)
        self.assertEqual(before, evidence.read_bytes())
        self.assertEqual(len(self.prompts()), 1)
        self.restore(current)
        self.assertEqual(self.run_job("one", spend_scope=self.a), first)
        self.assertEqual(self.run_job("two", spend_scope=self.a)["waitingReason"], "budget_exhausted")
        self.assertEqual(len(self.prompts()), 1)
        account.settle(self.root, "one", 0, "3" * 64)
        self.assertEqual(self.run_job("two", spend_scope=self.a)["state"], "completed")
        self.assertEqual(len(self.prompts()), 2)

    def test_conserved_total_cannot_move_to_another_legal_group(self):
        groups = [dict(key=step, steps=[step], capMicros=300000) for step in ("a", "b")]
        self.configure(scopeLimits=dict(version=1, requests=[dict(scope=self.a, capMicros=600000, groups=groups)]))
        a = account.stages.Allocation(self.a, "construction", "a")
        b = account.stages.Allocation(self.a, "construction", "b")
        self.assertEqual(self.run_job(spend_scope=a)["state"], "completed")
        self.assertEqual(self.run_job("second", spend_scope=a)["waitingReason"], "budget_exhausted")
        current = self.snapshot()
        with account._connection(self.root, write=True) as db:
            db.execute("UPDATE charges SET step='b' WHERE invocation='job'")
        self.assertEqual(self.run_job("second", spend_scope=a)["waitingReason"], "budget_unavailable")
        with self.assertRaises(account.BudgetError):
            account.settle(self.root, "job", 0, "4" * 64)
        self.assertEqual(len(self.prompts()), 1)
        self.restore(current)
        self.assertEqual(self.run_job("second", spend_scope=b)["state"], "completed")
        self.assertEqual(len(self.prompts()), 2)

    def test_account_and_witness_rollback_on_failed_transition(self):
        self.configure()
        original = account.history.reserve

        def fail(*args):
            original(*args)
            raise OSError("injected before commit")

        with patch.object(account.history, "reserve", side_effect=fail):
            self.assertEqual(self.reserve("work", self.a)[1], "budget_unavailable")
        self.assertEqual(account.status(self.root)["heldMicros"], 0)
        self.assertNotIn("reconciliationRequired", account.status(self.root))
        self.assertIsNone(self.reserve("work", self.a)[1])
        original = account.history.settle
        with patch.object(account.history, "settle", side_effect=fail), self.assertRaises(OSError):
            account.settle(self.root, "work", 150000, "5" * 64)
        self.assertEqual(account.status(self.root)["heldMicros"], 300000)
        self.assertEqual(account.settle(self.root, "work", 150000, "5" * 64)["spentMicros"], 150000)

    def test_missing_witness_cannot_be_built_from_remaining_balance(self):
        self.configure()
        file = self.root / account.history.FILE
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        before = file.read_bytes()
        file.rename(file.with_suffix(".saved"))
        self.assertEqual(self.reserve("work", self.a)[1], "budget_unavailable")
        self.assertEqual(self.run_job(spend_scope=self.a)["state"], "resource_waiting")
        self.assertFalse(self.prompts())
        self.assertFalse(file.exists())
        file.with_suffix(".saved").rename(file)
        self.assertEqual(before, file.read_bytes())
        self.assertEqual(self.run_job(spend_scope=self.a)["state"], "completed")

    def test_settlement_and_policy_restore_are_seen_without_charge_count_change(self):
        self.configure()
        self.assertIsNone(self.reserve("work", self.a)[1])
        prior = self.snapshot()
        account.settle(self.root, "work", 170000, "2" * 64)
        settled = self.snapshot()
        self.restore(prior)
        self.assertTrue(account.status(self.root)["reconciliationRequired"])
        self.restore(settled)
        self.configure(cap=170000, revision=1)
        self.restore(settled)
        self.assertTrue(account.status(self.root)["reconciliationRequired"])
        self.assertEqual(self.reserve("again", self.a)[1], "budget_unavailable")


if __name__ == "__main__":
    unittest.main()
