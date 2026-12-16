"""Regression coverage for the canonical task ledger and local authorization."""
import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from channel_tasks import (BlockedError, ChannelTasks, InvalidTransitionError,
                           RevisionConflictError, StoreCorruptError, ValidationError)

HERE = Path(__file__).resolve().parent


def claim(path, task_id, barrier, results):
    store = ChannelTasks(path)
    barrier.wait(timeout=10)
    try:
        started = store.start(task_id)
        results.put(("started", started["revision"]))
    except RevisionConflictError:
        results.put(("conflict", store.get_task(task_id)["revision"]))


class CanonicalLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "channel-tasks.json"
        self.store = ChannelTasks(self.path)
        self.store.create_channel("team", "lead", members=["other"], channel_id="team")
        self.task = self.store.post_message("team", "original")
        self.id = self.task["id"]

    def test_concurrent_claims_one_committed_start(self):
        ctx = multiprocessing.get_context("spawn")
        barrier, results = ctx.Barrier(2), ctx.Queue()
        processes = [ctx.Process(target=claim, args=(self.path, self.id, barrier, results)) for _ in range(2)]
        try:
            for p in processes:
                p.start()
            for p in processes:
                p.join(20)
                self.assertEqual(p.exitcode, 0)
            observed = [results.get(timeout=3), results.get(timeout=3)]
            self.assertCountEqual([r[0] for r in observed], ["started", "conflict"])
            actual = ChannelTasks(self.path).get_task(self.id)
            self.assertEqual(actual["state"], "running")
            self.assertEqual(actual["revision"], self.task["revision"] + 1)
            self.assertTrue(all(r[1] == actual["revision"] for r in observed))
        finally:
            for p in processes:
                if p.is_alive():
                    p.terminate()
                    p.join()
            results.close()

    def test_stale_start_cannot_erase_new_approval(self):
        stale = ChannelTasks(self.path)
        item = self.store.add_attention("approval", "approve", task_id=self.id)
        with self.assertRaises(RevisionConflictError):
            stale.start(self.id)
        self.assertEqual(stale.get_attention(item["id"])["state"], "open")
        with self.assertRaises(BlockedError):
            stale.start(self.id)
        self.assertEqual(ChannelTasks(self.path).get_task(self.id)["state"], "queued")

    def test_repeated_start_and_terminal_completion_cannot_rewrite(self):
        self.store.start(self.id)
        with self.assertRaises(InvalidTransitionError):
            self.store.start(self.id)
        result = {"output": [1]}
        self.store.complete(self.id, result)
        result["output"].append(2)
        self.store.get_task(self.id)["result"]["output"].append(3)
        with self.assertRaises(InvalidTransitionError):
            self.store.complete(self.id, "late")
        self.assertEqual(self.store.get_task(self.id)["result"], {"output": [1]})

    def test_open_decisions_block_start_and_completion(self):
        self.store.start(self.id)
        q = self.store.add_attention("question", "answer", task_id=self.id)
        for command in (self.store.start, self.store.complete):
            with self.assertRaises(BlockedError):
                command(self.id)
        self.store.answer_question(q["id"], "yes")
        self.store.start(self.id)
        self.store.complete(self.id)
        self.assertEqual(self.store.get_task(self.id)["state"], "completed")

    def test_failed_child_is_not_a_completed_dependency(self):
        self.store.start(self.id)
        child = self.store.delegate(self.id, "other", "child")
        self.store.start(child["id"])
        self.store.fail(child["id"], "failure")
        with self.assertRaises(BlockedError):
            self.store.start(self.id)
        with self.assertRaises(BlockedError):
            self.store.complete(self.id)
        self.store.resume(self.id)
        self.assertEqual(self.store.get_task(self.id)["state"], "waiting")
        self.store.start(child["id"])
        self.store.complete(child["id"])
        self.store.start(self.id)

    def test_paused_parent_blocks_child_start(self):
        self.store.start(self.id)
        child = self.store.delegate(self.id, "other", "child")
        self.store.pause(self.id)
        with self.assertRaises(BlockedError):
            self.store.start(child["id"])
        self.store.resume(self.id)
        self.store.start(child["id"])

    def test_approval_does_not_undo_manual_pause(self):
        self.store.start(self.id)
        item = self.store.add_attention("approval", "approve", task_id=self.id)
        self.store.pause(self.id)
        self.store.decide_approval(item["id"], True)
        self.assertEqual(self.store.get_task(self.id)["state"], "paused")

    def test_approval_does_not_undo_earlier_rejection(self):
        self.store.start(self.id)
        a = self.store.add_attention("approval", "a", task_id=self.id)
        b = self.store.add_attention("approval", "b", task_id=self.id)
        self.store.decide_approval(a["id"], False)
        self.store.decide_approval(b["id"], True)
        self.assertEqual(self.store.get_task(self.id)["state"], "paused")

    def test_truthy_string_is_not_approval(self):
        item = self.store.add_attention("approval", "approve", task_id=self.id)
        with self.assertRaises(ValidationError):
            self.store.decide_approval(item["id"], "false")
        self.assertEqual(self.store.get_attention(item["id"])["state"], "open")

    def test_child_completion_preserves_parent_approval(self):
        self.store.start(self.id)
        child = self.store.delegate(self.id, "other", "child")
        self.store.start(child["id"])
        item = self.store.add_attention("approval", "approve", task_id=self.id)
        with self.assertRaises(BlockedError):
            self.store.complete(child["id"])
        self.store.decide_approval(item["id"], True)
        self.store.complete(child["id"])
        self.assertEqual(self.store.get_task(self.id)["state"], "queued")

    def test_reads_and_invalid_update_do_not_mutate_member_list(self):
        ch = self.store.get_channel("team")
        ch["members"].append("intruder")
        with self.assertRaises(ValidationError):
            self.store.update_channel("team", add_members=["ok", "not a member name"])
        self.assertEqual(self.store.get_channel("team")["members"], ["lead", "other"])
        self.store.save()
        self.assertEqual(ChannelTasks(self.path).get_channel("team")["members"], ["lead", "other"])

    def test_corruption_during_write_preserved(self):
        self.path.write_text("broken")
        with self.assertRaises(StoreCorruptError):
            self.store.start(self.id)
        self.assertEqual(self.path.read_text(), "broken")
        with self.assertRaises(StoreCorruptError):
            self.store.save()

    def test_both_cli_entries_use_same_existing_store(self):
        env = {**os.environ, "CHANNEL_TASKS_DB": str(self.path)}
        def call(script, *args):
            p = subprocess.run([sys.executable, str(script), *args], env=env,
                               cwd=self.path.parent, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        a, b = HERE / "channel_tasks.py", HERE.parent / "orca/channel_tasks.py"
        call(a, "start", self.id)
        self.assertEqual(call(b, "show", self.id)["state"], "running")
        call(b, "complete", self.id, "--result", "output")
        self.assertEqual(call(a, "show", self.id)["result"], "output")
        self.assertEqual({p.name for p in self.path.parent.iterdir()}, {self.path.name, self.path.name + ".lock"})


if __name__ == "__main__":
    unittest.main()
