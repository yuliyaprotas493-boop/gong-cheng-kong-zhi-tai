"""B1.4. Real SQLite, Rust, local clients and independently restarted senders."""
from concurrent.futures import ThreadPoolExecutor
import json
import multiprocessing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

import model_resources as mr
import spend_account as account
import spend_intent
import test_model_resources as models
from test_spend_account import policy


def compete(root, key, invocation, start, results):
    start.wait(10)
    result = account.reserve(root, {"sourceId": "oc", "model": "oc/model"}, {"funding": "free"},
                             invocation, "a" * 64, key)
    results.put((invocation, key, result[1]))


class Limits(unittest.TestCase):
    factory = models.ResourceTests.factory
    run_job = models.ResourceTests.run_job
    prompts = models.ResourceTests.prompts

    def setUp(self):
        models.ResourceTests.setUp(self)
        self.db = self.root / "private-a"
        self.contract = {"requestId": "shared-name"}
        self.a = account.scope(self.db, self.contract)
        self.b = account.scope(self.root / "private-b", self.contract)
        self.assertNotEqual(self.a, self.b)

    def configure(self, cap=600_000, revision=0, **changes):
        raw = dict(policy(reserve=300_000), unit="CREDIT", scopeLimits={"version": 1, "requests": [
            dict(scope=self.a, capMicros=cap), dict(scope=self.b, capMicros=800_000)]})
        raw.update(changes)
        account.configure(self.root, raw, expected_revision=revision)
        return raw

    def reserve(self, invocation, key):
        return account.reserve(self.root, self.bindings[0], self.index["oc"], invocation, "a" * 64, key)

    def race(self, keys):
        ctx = multiprocessing.get_context("spawn")
        start, results = ctx.Barrier(2), ctx.Queue()
        workers = [ctx.Process(target=compete, args=(self.root, key, f"call-{i}", start, results))
                   for i, key in enumerate(keys)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(15)
            self.assertEqual(w.exitcode, 0)
        rows = [results.get(timeout=2) for _ in workers]
        self.assertCountEqual([r[2] for r in rows], [None, "budget_exhausted"])
        return next(r[:2] for r in rows if not r[2])

    def test_f02_plan_and_replan_share_one_scope(self):
        self.configure(routes=policy(reserve=200_000)["routes"])
        self.assertIsNone(self.reserve("plan", self.a)[1])
        self.configure(revision=1)
        self.race([self.a, self.a])
        contract = dict(self.contract, planRevision=77, goalId="late")
        self.assertEqual(account.scope(self.db, contract), self.a)
        usage = account.goal_usage(self.root, self.db, contract)
        self.assertEqual((usage["heldMicros"], usage["availableMicros"]), ("500000", "100000"))
        self.assertEqual(account.status(self.root)["availableMicros"], 500_000)
        self.assertEqual(account.routing_snapshot(self.root, self.a)[0].available, 100_000)
        self.assertEqual(self.run_job("replan", spend_scope=self.a)["waitingReason"], "budget_exhausted")
        self.assertFalse(self.clients)

    def test_f03_shared_balance_and_reconciliation(self):
        self.configure(800_000, routes=policy()["routes"])
        winner, key = self.race([self.a, self.b])
        result = account.settle(self.root, winner, 100_000, "a" * 64)
        self.assertEqual(result["availableMicros"], 900_000)
        self.assertEqual(account.settle(self.root, winner, 100_000, "a" * 64), result)
        self.assertIsNone(self.reserve("retry", self.b if key == self.a else self.a)[1])
        with self.assertRaises(account.BudgetError):
            account.settle(self.root, "retry", 100_000, "a" * 64)
        self.assertEqual(account.status(self.root)["heldMicros"], 800_000)

    def test_f04_private_ledger_identity_and_zero_limit(self):
        self.configure(0)
        for key in (None, self.a, "f" * 64):
            self.assertIsNotNone(self.reserve("blocked", key)[1])
        self.assertIsNone(self.reserve("other", self.b)[1])
        usage = account.goal_usage(self.root, self.db, self.contract)
        self.assertEqual((usage["state"], usage["availableMicros"]), ("empty", "0"))
        self.assertNotIn("heldMicros", usage)
        self.assertNotIn(self.b, json.dumps(usage))

    def test_inconsistent_aggregate_blocks_new_hold_and_in_flight_marker(self):
        self.configure()
        hold, error = self.reserve("first", self.a)
        self.assertIsNone(error)
        record = dict(invocation="first", fingerprint="a" * 64)
        with account._connection(self.root, write=True) as db:
            db.execute("UPDATE balance SET held=0")
        self.assertEqual(self.reserve("second", self.a), (None, "budget_unavailable"))
        saved = []
        self.assertFalse(spend_intent.publish(self.root, self.root / "probe", record, hold, 1,
                                             lambda *_: saved.append(True), scope=self.a))
        self.assertFalse(saved)
        with account._connection(self.root) as db:
            rows = db.execute("SELECT invocation,published FROM charges").fetchall()
            self.assertEqual([tuple(r) for r in rows], [("first", 0)])
        self.assertFalse(self.prompts())

    def test_f05_change_after_hold_or_revoke(self):
        self.configure()

        def lower():
            if account.status(self.root)["heldMicros"]:
                self.configure(0, 1)
            return True

        self.assertEqual(self.run_job(spend_scope=self.a, before_prompt=lower)["waitingReason"], "budget_changed")
        self.configure(revision=2)
        rec = self.run_job("other", spend_scope=self.a,
                           before_prompt=lambda: account.status(self.root)["heldMicros"] == 0)
        self.assertEqual(rec["waitingReason"], "authorization_changed")
        self.assertFalse(self.prompts())
        self.assertEqual(account.status(self.root)["heldMicros"], 0)

    def test_f05_process_loss_and_two_fresh_recoveries(self):
        self.configure()
        script = """
import sys, os
# os._exit deliberately skips atexit. Use one-shot Rust children here.
os.environ["CONSOLE_CORE_STREAM"] = "0"
from pathlib import Path
import test_model_resources as models, model_resources as mr
case = models.ResourceTests()
case.setUp()
case.root = Path(sys.argv[1])
original = mr.atomic_json
def interrupt(path, rec):
    if case.prompts() and rec.get('state') == 'completed':
        with (case.root / 'sends').open('a') as f:
            f.write(str(len(case.prompts())))
        if sys.argv[3] == 'saved':
            original(path, rec)
        os._exit(19)
    return original(path, rec)
mr.atomic_json = interrupt
print(case.run_job(sys.argv[3], spend_scope=sys.argv[2])['state'])
"""
        for invocation, state in (("unknown", "needs_review"), ("saved", "completed")):
            args = [sys.executable, "-c", script, str(self.root), self.a, invocation]
            self.assertEqual(subprocess.run(args, cwd=Path(__file__).parent).returncode, 19)
            for _ in range(2):
                out = subprocess.check_output(args, cwd=Path(__file__).parent, text=True)
                self.assertEqual(out.strip(), state)
        self.assertEqual((self.root / "sends").read_text(), "11")
        self.assertEqual(account.status(self.root)["heldMicros"], 600_000)

    def test_upgrade_without_attribution_and_offline_restore(self):
        account.configure(self.root, dict(policy(), unit="CREDIT"), expected_revision=0)
        self.assertIsNone(self.reserve("legacy", None)[1])
        self.db.write_text('{"channel": "local"}')
        (self.root / "resource-receipts").mkdir()
        (self.root / "resource-receipts/legacy.json").write_text('{"state":"in_flight"}')
        self.configure(revision=1)
        with self.assertRaises(account.BudgetError):
            account.configure(self.root, dict(policy(), unit="CREDIT"), expected_revision=2)
        with account._connection(self.root) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertIsNone(db.execute("SELECT scope FROM charges").fetchone()[0])
        account.settle(self.root, "legacy", 1, "a" * 64)
        self.assertEqual(self.reserve("new", self.a)[1], "budget_unavailable")
        import tempfile
        with tempfile.TemporaryDirectory() as backup:
            replica = shutil.copytree(self.root, Path(backup) / "stopped")
            self.assertEqual(account.status(replica), account.status(self.root))
            self.assertEqual((replica / self.db.name).read_text(), self.db.read_text())
            self.assertTrue((replica / "resource-receipts/legacy.json").exists())
            self.assertEqual(account.routing_snapshot(replica, self.a)[1], "budget_unavailable")
            with account._connection(replica, write=True) as db, self.assertRaises(sqlite3.IntegrityError):
                db.execute("""INSERT INTO charges(invocation,fingerprint,route,revision,reserved,created,scope)
                              VALUES('old','f','r',2,1,0,?)""", (self.a,))

    def test_settlement_overrun_freezes_only_affected_scope(self):
        self.configure(900_000)
        for call in ("a", "b"):
            self.assertIsNone(self.reserve(call, self.a)[1])
        with ThreadPoolExecutor(2) as ex:
            list(ex.map(lambda call: account.settle(self.root, call, 310_000 if call == "a" else 0,
                                                   call * 64), ("a", "b")))
        self.assertEqual(account.status(self.root)["spentMicros"], 310_000)
        self.assertEqual(self.reserve("c", self.a)[1], "budget_exhausted")
        self.assertIsNone(self.reserve("c", self.b)[1])
        self.assertTrue(account.goal_usage(self.root, self.db, self.contract)["frozen"])

    def test_policy_checks_and_scope_at_publish(self):
        for limits in (None, {"version": 99, "requests": []}, {"version": 1, "requests": [
                {"scope": self.a, "capMicros": 2**63}]}):
            with self.assertRaises(account.BudgetError):
                self.configure(scopeLimits=limits)
        self.configure()
        hold, _ = self.reserve("a", self.a)
        rec = dict(invocation="a", fingerprint="a" * 64)
        persist = unittest.mock.Mock()
        self.assertFalse(spend_intent.publish(self.root, None, rec, hold, 1, persist, scope=self.b))
        persist.assert_not_called()
        self.assertTrue(spend_intent.publish(self.root, None, rec, hold, 1, persist, scope=self.a))
        with self.assertRaises(account.BudgetError):
            spend_intent.publish(self.root, None, rec, hold, 1, persist, scope=self.a)
        persist.assert_called_once()

    def test_project_limits_share_same_charge_and_preserve_membership(self):
        limits = dict(version=1, projects=[dict(projectId="p", capMicros=500_000, maxCalls=1)],
                      requests=[dict(scope=k, projectId="p", capMicros=500_000) for k in (self.a, self.b)])
        self.configure(scopeLimits=limits)
        self.assertIsNone(self.reserve("a", self.a)[1])
        self.assertEqual(self.reserve("b", self.b)[1], "budget_exhausted")
        account.settle(self.root, "a", 0, "a" * 64)
        self.assertEqual(self.reserve("b", self.b)[1], "budget_exhausted")
        with self.assertRaises(account.BudgetError):
            self.configure(revision=1)
        self.assertEqual(account.status(self.root)["revision"], 1)
