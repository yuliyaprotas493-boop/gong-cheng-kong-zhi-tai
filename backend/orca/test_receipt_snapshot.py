"""Receipt reconciliation is shared only within one read-only projection."""
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks, BlockedError
from channels.goal_origin import receipt_group
import dispatch_receipts
import goal_runner
import goal_wakeup
import spend_account
import step_history
from test_budgeted_elastic import prices
import test_goal_runner


class ReceiptSnapshot(unittest.TestCase):
    def setUp(self):
        c = self.c = test_goal_runner.GoalRunnerTests()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.contract["steps"] = [dict(c.contract["steps"][0], key=k, instruction=k) for k in "abc"]
        self.root = c.create()
        spend_account.configure(c.root, prices(100, ("oc", "oc/model", 10)), expected_revision=0)
        self.receipts = c.root / "resource-receipts"
        self.receipts.mkdir(mode=0o700)
        self.store = ChannelTasks.goal_view(c.db, c.id)
        self.loaded = goal_runner.load_goal(self.store, c.id)

    def states(self):
        report = goal_runner.snapshot_status(self.store, self.c.id, self.loaded, db=self.c.db)
        return [s["state"] for s in report["steps"]]

    def inspect(self):
        c = self.c
        row = dict(id=c.id, authorizationDigest=goal_wakeup.authorization_digest(c.db, self.root),
                   autoReview=False, repairLimit=0)
        return goal_wakeup.inspect_goal(dict(db=str(c.db), dataDir=str(c.root)), row, store=self.store)

    def once(self, fn):
        with patch.object(os, "scandir", wraps=os.scandir) as scan, patch.object(
                spend_account, "_connection", wraps=spend_account._connection) as connections:
            result = fn()
        self.assertEqual(sum(a.args == (self.receipts,) for a in scan.call_args_list), 1)
        self.assertEqual(connections.call_count, 1)
        return result

    def test_same_view_observes_rollback_and_recovery(self):
        c = self.c
        group = receipt_group(c.db, c.contract)[:24]
        orphan = self.receipts / ("review-v3-" + group + "-" + "a" * 64 + ".json")
        self.assertEqual(self.once(self.states), ["ready"] * 3)
        self.assertEqual(self.once(self.inspect), "ready")
        orphan.write_text("{}")
        with self.assertRaises(BlockedError):
            step_history.verify_store(self.store, c.root, self.loaded[2][0])
        # The orphan is rejected before the budget lookup.
        for fn, expected in ((self.states, ["reconciliation_required"] * 3), (self.inspect, "waiting")):
            with patch.object(os, "scandir", wraps=os.scandir) as scan:
                self.assertEqual(fn(), expected)
                self.assertEqual(sum(a.args == (self.receipts,) for a in scan.call_args_list), 1)
        orphan.rename(c.root / "offline")
        self.assertEqual(self.once(self.states), ["ready"] * 3)
        self.assertEqual(self.once(self.inspect), "ready")

    def test_legacy_scan_stops_before_output(self):
        for indent in (None, 2):
            receipt = dict(invocation="review-v2-" + "a" * 64, fingerprint="b" * 64, output="private")
            stream = io.BytesIO(json.dumps(receipt, indent=indent).encode())
            self.assertEqual(dispatch_receipts._header(stream), receipt["fingerprint"])
            self.assertTrue(stream.read().startswith(b','))

    def test_legacy_header_once_and_only_matching_step_blocked(self):
        _, goal, tasks = self.loaded
        fp, = dispatch_receipts._inputs(self.store, goal, tasks[0], self.c.root)
        name = "task-v2-" + "c" * 64
        old = self.receipts / (name + ".json")
        old.write_text(json.dumps(dict(invocation=name, fingerprint=fp, output="private"), indent=2))
        foreign = self.receipts / ("task-v3-" + "f" * 24 + "-" + "d" * 64 + ".json")
        foreign.write_text("private")
        opened = []
        original = Path.open

        def observe(path, *args, **kwargs):
            if path.parent == self.receipts:
                opened.append(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", observe):
            self.assertEqual(self.once(self.states), ["reconciliation_required", "ready", "ready"])
            self.assertEqual(self.once(self.inspect), "ready")
        self.assertEqual(opened, [old, old])
        old.write_text("{}")
        self.assertEqual(self.once(self.states), ["reconciliation_required"] * 3)
        self.assertEqual(self.once(self.inspect), "waiting")
        old.rename(self.c.root / "offline")
        self.assertEqual(self.once(self.states), ["ready"] * 3)

    def test_adoption_and_dependency_share_reader_with_waiting_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        import spend_intent
        import task_text

        c = self.c
        c.tick()
        store = ChannelTasks(c.db)
        task = store.get_task(c.ids["a"])
        run = task["textExecution"]
        record = json.loads((self.receipts / (run["invocation"] + ".json")).read_text())
        ready = threading.Event()

        def writer():
            with spend_account._connection(c.root, write=True) as db:
                db.execute("UPDATE balance SET held=held")
                db.execute("UPDATE witness.authority SET revision=revision")
                ready.set()

        with ThreadPoolExecutor(max_workers=1) as workers:
            with spend_intent.Evidence(c.root) as proof:
                self.assertTrue(proof.matches(record, task=task, store=store))
                pending = workers.submit(writer)
                self.assertTrue(ready.wait(5))
                self.assertFalse(pending.done())
                # No timing assumption about SQLite entering its pending phase.
                # Both checks must run against the first reader even before it does.
                with patch.object(spend_account, "_connection", side_effect=AssertionError("nested account reader")):
                    self.assertIs(spend_intent.replay(c.root, record, task=task, store=store,
                                                     proof=proof, adopting=True), record)
                    self.assertEqual(task_text.read_output(c.root, task, store, proof), record["output"])
                    with self.assertRaises(spend_account.BudgetError):
                        proof.connection(c.root / "different")
            pending.result(timeout=5)

    def test_foreign_snapshot_rejected_even_with_copied_receipt(self):
        import spend_intent
        import tempfile

        c = self.c
        c.tick()
        store = ChannelTasks(c.db)
        task = store.get_task(c.ids["a"])
        name = task["textExecution"]["invocation"] + ".json"
        record = json.loads((self.receipts / name).read_text())
        with tempfile.TemporaryDirectory() as directory, spend_intent.Evidence(c.root) as proof:
            self.assertTrue(proof.matches(record, task=task, store=store))
            other = Path(directory)
            (other / "resource-receipts").mkdir()
            (other / "resource-receipts" / name).write_text(json.dumps(record))
            for funded in (False, True):
                if funded:
                    spend_account.configure(other, prices(100, ("oc", "oc/model", 1)), expected_revision=0)
                for adopting in (False, True):
                    result = spend_intent.replay(other, record, task=task, store=store, proof=proof, adopting=adopting)
                    self.assertEqual((result["state"], result["output"]), ("needs_review", ""))
