"""Differential and failure tests for cancellation and goal display only."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import unittest
import weakref
from unittest.mock import patch

import test_goal_runner as cases
from channel_tasks import ChannelTasks, StoreCorruptError
import channel_tasks_offsets as offsets
import channel_tasks_projection as projection
from acp_client import AcpClient


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.case = case = cases.GoalRunnerTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.create()
        self.db, self.goal, self.task = case.db, case.id, case.ids["a"]
        self.key = (self.db.absolute(), self.goal)

    def enlarge(self):
        store = ChannelTasks(self.db)
        store.create_channel("other", "muse.1", instructions="other brief", channel_id="other")
        # Put unrelated, multi-byte data on both sides of selected records.
        tasks = store._data["tasks"]
        for n in range(200):
            key = f"other-{n}"
            tasks[key] = dict(id=key, parent=None, root=key, channel_id="other",
                              instruction="🚀其他" + "x" * 1800, state="waiting", revision=1)
        for key in (self.goal, self.task):
            tasks[key] = tasks.pop(key)
        store.save()

    def compare(self):
        def status(view):
            return cases.gr.snapshot_status(view, self.goal, cases.gr.load_goal(view, self.goal))
        expected = status(ChannelTasks(self.db))
        for _ in range(2):
            view = ChannelTasks.goal_view(self.db, self.goal)
            self.assertEqual(status(view), expected)
            self.assertFalse(any(hasattr(view, m) for m in
                                 ("save", "begin_text", "start", "text_authorized", "accept_goal")))
        return view

    def test_small_then_large_multichannel_blocked_and_dependency_text(self):
        self.compare()
        self.assertNotIn(self.key, offsets._recent)
        self.enlarge()
        view = self.compare()
        self.assertIn(self.key, offsets._recent)
        with patch.object(projection, "_project", side_effect=AssertionError("unexpected scan")):
            self.compare()
        self.assertEqual(json.loads(view.text_input(self.task))["goal"]["originalInput"],
                         self.case.contract["originalInput"])
        self.case.tick(limit=1)
        self.case.approve("a")
        self.case.tick(limit=1)
        view = self.compare()
        self.assertEqual(json.loads(view.text_input(self.case.ids["b"]))["goal"]["dependencies"][0]["output"],
                         "reply")
        ChannelTasks(self.db).add_attention("approval", "owner review", task_id=self.goal)
        self.compare()

    def test_fallback_on_nonlocal_ancestor_or_selector_error(self):
        self.enlarge()
        with patch.object(projection, "_project", side_effect=ValueError("unsupported")):
            self.compare()
        store = ChannelTasks(self.db)
        store._data["tasks"][self.goal]["parent"] = "other-0"
        store._data["tasks"]["other-0"]["state"] = "paused"
        store.save()
        with patch.object(ChannelTasks, "_load", wraps=ChannelTasks._load) as fallback:
            self.compare()
            self.assertEqual(fallback.call_count, 2)

    def test_cached_byte_offset_mismatch_rebuilds(self):
        self.enlarge()
        self.compare()
        original = offsets._recent[self.key]
        revision, rows, checksum = original
        moved = ((rows[0][0], rows[0][1], 0, *rows[0][3:]), *rows[1:])
        offsets._recent[self.key] = revision, moved, offsets._checksum(self.key, revision, moved)
        self.compare()
        self.assertEqual(offsets._recent[self.key], original)
        offsets._recent[self.key] = revision, rows[:-1], checksum
        self.compare()
        self.assertEqual(offsets._recent[self.key], original)

    def test_unbounded_metadata_is_never_indexed(self):
        self.enlarge()
        store = ChannelTasks(self.db)
        for n in range(260):
            store._data["channels"][f"x-{n}"] = {"id": f"x-{n}", "instructions": "private"}
        store.save()
        self.compare()
        self.assertNotIn(self.key, offsets._recent)

    def test_parallel_readers_cannot_mutate_each_others_tasks(self):
        self.enlarge()
        self.compare()
        def read(i):
            view = ChannelTasks.goal_view(self.db, self.goal)
            row = view._task_ref(self.task)
            old = row["instruction"]
            row["instruction"] = str(i)
            return old

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(read, range(12))), ["研究 A"] * 12)
        self.compare()

    def test_no_retained_store_and_unchanged_mtime_cancellation(self):
        self.enlarge()
        store = ChannelTasks(self.db)
        store._data["tasks"][self.task]["state"] = "cancelled"
        reference = weakref.ref(store)
        probe = store.cancellation_check(self.task)
        del store
        self.assertIsNone(reference())
        self.assertFalse(probe())
        old = self.db.stat()
        raw = self.db.read_bytes()
        # queued -> cancelled, compensate for the extra bytes elsewhere.
        data = json.loads(raw)
        data["tasks"][self.task]["state"] = "cancelled"
        data["tasks"]["other-0"]["instruction"] = data["tasks"]["other-0"]["instruction"][:-3]
        updated = (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode()
        self.assertEqual(len(updated), len(raw))
        self.db.write_bytes(updated)
        os.utime(self.db, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertTrue(probe())
        self.db.write_bytes(raw)
        self.assertFalse(probe())

    def test_replacement_mid_digest_and_missing_task_stop_the_client(self):
        probe = ChannelTasks(self.db).cancellation_check(self.task)
        self.assertFalse(probe())
        replacement = self.db.with_suffix(".new")
        replacement.write_bytes(self.db.read_bytes())
        original = hashlib.file_digest
        def race(*args):
            result = original(*args)
            replacement.replace(self.db)
            return result

        client = object.__new__(AcpClient)
        client.cancel_check, client.cancel_check_failed = probe, False
        # One unrelated atomic replacement is safe to recheck.
        def once(*args):
            if replacement.exists():
                return race(*args)
            return original(*args)

        with patch.object(hashlib, "file_digest", once):
            self.assertFalse(client._cancelled())
            self.assertFalse(client.cancel_check_failed)

        def churn(*args):
            replacement.write_bytes(self.db.read_bytes())
            return race(*args)
        with patch.object(hashlib, "file_digest", churn):
            self.assertTrue(client._cancelled())
            self.assertTrue(client.cancel_check_failed)
        self.assertFalse(probe())
        data = json.loads(self.db.read_bytes())
        del data["tasks"][self.task]
        self.db.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            probe()
        self.db.unlink()
        with self.assertRaises(ValueError):
            probe()

    def test_corrupt_unrelated_event_is_not_hidden_by_indexes(self):
        self.enlarge()
        probe = ChannelTasks(self.db).cancellation_check(self.task)
        self.assertFalse(probe())
        self.compare()
        data = json.loads(self.db.read_bytes())
        data["mobile_events"]["foreign"] = {"seq": -1}
        self.db.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            probe()
        with self.assertRaises(StoreCorruptError):
            ChannelTasks.goal_view(self.db, self.goal)


if __name__ == "__main__":
    unittest.main()
