"""Delegated proof reads on isolated ledgers, with simulated model clients."""
from contextlib import contextmanager
import json
import os
import socket
import tempfile
import unittest
from unittest.mock import patch

import test_owner_evidence as fixture
from channel_tasks import ChannelTasks, BlockedError
import channel_tasks_projection as projection
import accepted_cost
import delegated_goal
import step_proof


@contextmanager
def finished_goal():
    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
            patch.object(socket.socket, "connect", side_effect=AssertionError("offline only")):
        case = fixture.OwnerEvidence()
        try:
            case.setUp()
            case.finish()
            yield case
        finally:
            case.doCleanups()


def add_archive(case, count):
    store = ChannelTasks(case.db)
    store.create_channel("archive", "muse.1", channel_id="other")
    for i in range(count):
        key = f"archive-{i}"
        store._data["tasks"][key] = dict(
            id=key, root=key, parent=None, channel_id="other", owner="muse.1",
            state="completed", revision=2, instruction=f"测试任务🚀 {i}" + "x"*2048,
            result={"items": [i, True]}, error=None, created_at="2026-01-01",
            updated_at="2026-01-02")
    store.save()


def ledger_state(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, path.read_bytes()


class GoalProofProjection(unittest.TestCase):
    def setUp(self):
        self.case = case = self.enterContext(finished_goal())
        self.cfg = fixture.wake.read_config(case.path)
        self.db, self.goal = case.db, case.goal
        self.root = ChannelTasks(self.db).get_task(self.goal)
        self.contract = self.root["goalContract"]["contract"]
        self.request = self.contract["requestId"]

    def large(self):
        add_archive(self.case, 128)
        self.assertGreater(self.db.stat().st_size, 256*1024)

    def dispatch(self):
        return delegated_goal.dispatchable(self.cfg, self.case.row, self.root)

    def evidence(self):
        return delegated_goal.evidence(self.cfg, self.case.row, self.root, readonly=True)

    def proof(self):
        return ChannelTasks.goal_proof(self.db, self.goal, self.request)

    def test_cold_then_warm_proof_keeps_ordinary_views_separate(self):
        expected = self.evidence()
        self.assertTrue(expected["ready"])
        self.large()
        store = ChannelTasks(self.db)
        records = store._data["goalPlanning"]
        original = records[self.request]
        records["unrelated"] = dict(original, envelope=dict(original["envelope"], requestId="unrelated"),
                                    invocation="another-plan")
        store.save()
        before = ledger_state(self.db)
        with patch.object(projection.JsonSnapshot, "read", side_effect=AssertionError("full ledger")), \
                patch.object(projection, "_project", wraps=projection._project) as scans:
            for i in range(2):
                plain = ChannelTasks.goal_view(self.db, self.goal)
                self.assertNotIn("goalPlanning", plain._data)
                self.assertNotIn("goalPlanning", plain._reader._data)
                proof = self.proof()
                self.assertEqual(proof._data["goalPlanning"], {self.request: original})
                self.assertEqual(proof.get_task(self.goal), self.root)
                self.assertEqual(proof.children_of(self.goal), store.children_of(self.goal))
                self.assertNotIn("archive-0", proof._reader._data["tasks"])
                self.assertFalse(hasattr(proof, "save"))
                proof._data["goalPlanning"][self.request]["scope"] = "detached"
                self.assertTrue(self.dispatch())
                self.assertEqual(self.evidence(), expected)
                child = plain.get_task(self.root["goalContract"]["stepIds"]["b"])
                step_proof.dependencies(self.db, self.case.root, plain, child, handoff=True)
                if i == 0:
                    cold = scans.call_count
                    self.assertGreaterEqual(cold, 2)
                else:
                    self.assertEqual(scans.call_count, cold)
        self.assertEqual(ledger_state(self.db), before)

    def test_ambiguous_or_misplaced_proof_is_rejected_after_warming(self):
        for large in (False, True):
            if large:
                self.large()
            self.assertTrue(self.dispatch())
            self.assertFalse(accepted_cost.receipts_match(
                self.db, self.case.root, self.contract, [], keys=set(), goal_id="archive-0"))
            original = self.db.read_bytes()
            for change in ("task-key", "task-request", "duplicate-task", "duplicate-plan",
                           "task-channel", "task-root", "duplicate-id",
                           "plan-key", "seal", "binding", "plan-request"):
                with self.subTest(large=large, change=change):
                    data = json.loads(original)
                    task = data["tasks"][self.goal]
                    goal = task["goalContract"]
                    records = data["goalPlanning"]
                    record = records[self.request]
                    if change == "task-key":
                        task["id"] = "different"
                    elif change == "task-channel":
                        task["channel_id"] = "other"
                    elif change == "task-root":
                        task["root"] = "other"
                    elif change == "duplicate-id":
                        data["tasks"]["duplicate"] = dict(id=self.goal, parent=None, root="duplicate")
                    elif change == "task-request":
                        goal["contract"]["requestId"] = "different"
                    elif change == "duplicate-task":
                        data["tasks"]["duplicate"] = dict(task, id="duplicate", root="duplicate")
                    elif change == "duplicate-plan":
                        records["different"] = record
                    elif change == "plan-key":
                        records["different"] = records.pop(self.request)
                    elif change == "seal":
                        record["planningReceiptDigest"] = "0"*64
                    elif change == "binding":
                        goal["delegationBinding"]["config"] = "different"
                    else:
                        record["envelope"]["requestId"] = "different"
                    try:
                        self.db.write_text(json.dumps(data, ensure_ascii=False))
                        before = ledger_state(self.db)
                        self.assertFalse(self.dispatch())
                        self.assertFalse(accepted_cost.receipts_match(
                            self.db, self.case.root, self.contract, [], keys=set()))
                        self.assertEqual(ledger_state(self.db), before)
                    finally:
                        self.db.write_bytes(original)
                    self.assertTrue(self.dispatch())

    def test_same_size_change_and_duplicate_calls_cannot_use_warm_offsets(self):
        self.large()
        proof = self.evidence()
        calls = [item[name] for item in proof["items"].values() for name in ("invocation", "reviewInvocation")]

        def match(ids):
            return accepted_cost.receipts_match(
                self.db, self.case.root, self.contract, ids, unit="CNY", goal_id=self.goal)

        self.assertTrue(match(calls))
        self.assertFalse(match(calls + calls[:1]))
        info = self.db.stat()
        original = self.db.read_bytes()
        record = self.proof()._data["goalPlanning"][self.request]
        seal = record["planningReceiptDigest"].encode()
        changed = original.replace(seal, b"0"*len(seal), 1)
        self.assertNotEqual(changed, original)
        self.db.write_bytes(changed)
        os.utime(self.db, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertFalse(match(calls))
        self.assertFalse(self.dispatch())
        self.db.write_bytes(original)
        self.assertEqual(self.evidence(), proof)

    def test_original_receipt_and_acceptance_history_rechecked_at_signoff(self):
        self.large()
        ready = self.case.command("results")
        self.assertTrue(ready["canAccept"])
        record = self.proof()._data["goalPlanning"][self.request]
        receipt = self.case.root / "resource-receipts" / (record["invocation"] + ".json")
        original = receipt.read_bytes()
        before = ledger_state(self.db)
        receipt.write_text(json.dumps(dict(json.loads(original), output="changed")))
        self.assertFalse(self.dispatch())
        self.assertFalse(self.evidence()["ready"])
        view = ChannelTasks.goal_view(self.db, self.goal)
        child = view.get_task(self.root["goalContract"]["stepIds"]["b"])
        with self.assertRaises(BlockedError):
            step_proof.dependencies(self.db, self.case.root, view, child)
        with self.assertRaises(ValueError):
            self.case.command("accept " + ready["token"] + " stale")
        self.assertEqual(ledger_state(self.db), before)
        receipt.write_bytes(original)
        self.assertTrue(self.dispatch())
        self.case.command("accept " + ready["token"] + " offline")
        accepted = self.case.command("status")
        self.assertEqual(accepted["phase"], "user_accepted")
        self.assertEqual(accepted["acceptanceSnapshot"], ready["evidenceSnapshot"])
        self.assertTrue(accepted["verified"])
        self.assertFalse(accepted["canAccept"])
        receipt.write_text(json.dumps(dict(json.loads(original), output="changed again")))
        after = self.case.command("results")
        self.assertFalse(after["verified"])
        self.assertEqual(after["results"], [])
        self.assertEqual(after["acceptanceSnapshot"], ready["evidenceSnapshot"])
        receipt.write_bytes(original)
        self.assertEqual(self.case.command("status"), accepted)
