"""Exercise the real channel event baseline, row reuse and atomic CAS."""
import hashlib
import json
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channel_tasks import ChannelTasks, RevisionConflictError, StoreCorruptError
from orca.snapshot_writer import _Writer


def compete(path, ready, release, results, identity):
    store = ChannelTasks(path)
    # Each process populates its byte index against exactly the same revision.
    store.save()
    ready.wait(timeout=10)
    release.wait(timeout=10)
    store._data["tasks"]["t-2"]["result"][0] = identity
    try:
        store.save()
        status = "winner"
    except RevisionConflictError:
        status = "conflict"
    results.put((status, store.get_task("t-2")["result"][0]))


class IndexedLedgerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "ledger.json"
        data = ChannelTasks._empty()
        for i in range(256):
            key = f"t-{i}"
            data["tasks"][key] = dict(id=key, root="t-0", revision=1, state="queued",
                                      result=[i, -0.0], instruction="任务🚀" + "x" * 1024,
                                      updated_at="2026")
        data["tasks"]["t-0"]["goalContract"] = {}
        self.path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
        self.store = ChannelTasks(self.path)
        self.store.save()
        self.assertEqual(len(self.store._store._segments), 256)

    def check_bytes(self):
        raw = (json.dumps(self.store._data, ensure_ascii=False, indent=1) + "\n").encode()
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.store._storage_revision, hashlib.sha256(raw).hexdigest())

    def test_direct_mutation_reorder_and_equal_numeric_types(self):
        tasks = self.store._data["tasks"]
        tasks["t-1"]["result"][0] = True
        tasks["t-2"]["result"][1] = 0.0
        tasks["t-3"]["revision"] = tasks["t-3"].pop("revision")
        tasks["t-5"]["result"].append({"more": [1]})
        tasks["t-4"] = tasks.pop("t-4")
        self.store.save()
        self.check_bytes()
        # Existing event equality ignores key order and Python-equal scalars.
        events = self.store.mobile_events_since("t-0")["items"]
        self.assertEqual([(e["kind"], e["taskId"]) for e in events], [("task_updated", "t-5")])
        tasks["t-5"]["result"][-1]["more"][0] = 2
        self.store.save()
        self.check_bytes()
        self.assertEqual(self.store.mobile_events_since("t-0")["latest"], 2)
        encoded = []
        original = _Writer.row

        def observe(writer, value, pad):
            if isinstance(value, dict) and "instruction" in value:
                encoded.append(value["id"])
            return original(writer, value, pad)

        with patch.object(_Writer, "row", observe):
            self.store.save()
            self.assertEqual(encoded, [])
        self.check_bytes()
        self.assertEqual(self.store.mobile_events_since("t-0")["latest"], 2)

    def test_bad_offset_reencodes_without_publishing_other_row(self):
        index = self.store._store._segments
        row, _, length, digest = index["t-1"]
        index["t-1"] = (row, index["t-2"][1], length, digest)
        self.store.save()
        self.check_bytes()

    def test_same_size_replacement_with_preserved_mtime(self):
        before = self.path.stat()
        raw = self.path.read_bytes().replace(b"queued", b"paused", 1)
        replacement = self.path.with_suffix(".new")
        replacement.write_bytes(raw)
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(replacement, self.path)
        self.store._data["tasks"]["t-1"]["state"] = "running"
        with self.assertRaises(RevisionConflictError):
            self.store.save()
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.store.get_task("t-0")["state"], "paused")
        self.assertEqual(self.store.get_task("t-1")["state"], "queued")

    def test_malformed_event_inputs_leave_store_unavailable(self):
        for table in ("tasks", "attention"):
            data = ChannelTasks._empty()
            data[table]["broken"] = None
            self.path.write_text(json.dumps(data))
            with self.assertRaises(StoreCorruptError):
                self.store.reload()
            self.assertIsNone(self.store._data)
            with self.assertRaises(StoreCorruptError):
                self.store.save()

    def test_corruption_and_failed_replace_never_leak_events(self):
        raw = self.path.read_bytes()
        self.store._data["tasks"]["t-1"]["state"] = "running"
        with patch("orca.task_snapshot.os.replace", side_effect=OSError("simulated")):
            with self.assertRaises(StoreCorruptError):
                self.store.save()
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertFalse(list(self.path.parent.glob("*.tmp")))
        self.assertEqual(self.store.mobile_events_since("t-0")["latest"], 0)
        self.store.save()
        self.path.write_bytes(raw[:-3])
        with self.assertRaises(StoreCorruptError):
            self.store.save()
        self.assertEqual(self.path.read_bytes(), raw[:-3])
        self.assertIsNone(self.store._data)

    def test_concurrent_indexed_writers_reconcile_to_one_event(self):
        ctx = multiprocessing.get_context("spawn")
        ready, release, results = ctx.Barrier(3), ctx.Event(), ctx.Queue()
        processes = [ctx.Process(target=compete, args=(self.path, ready, release, results, i))
                     for i in (42, 43)]
        try:
            for child in processes:
                child.start()
            ready.wait(timeout=15)
            release.set()
            for child in processes:
                child.join(timeout=15)
                self.assertEqual(child.exitcode, 0)
            outcomes = [results.get(timeout=3) for _ in processes]
            self.assertCountEqual([s for s, _ in outcomes], ["winner", "conflict"])
            self.store.reload()
            value = self.store.get_task("t-2")["result"][0]
            self.assertIn(value, (42, 43))
            self.assertEqual([v for _, v in outcomes], [value, value])
            self.assertEqual(self.store.mobile_events_since("t-0")["latest"], 1)
            self.check_bytes()
        finally:
            release.set()
            for child in processes:
                if child.is_alive():
                    child.terminate()
                    child.join()
            results.close()


if __name__ == "__main__":
    unittest.main()
