import hashlib
import json
import multiprocessing
import tempfile
import unittest
from pathlib import Path

from task_snapshot import JsonSnapshot, SnapshotConflict, SnapshotCorrupt


def writer(path, start, results, identity):
    store = JsonSnapshot(path)
    data, revision = store.read()
    start.wait(timeout=5)
    try:
        store.commit(revision, {**data, "worker": identity})
        results.put("committed")
    except SnapshotConflict:
        results.put("conflict")


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "tasks.json"
        self.store = JsonSnapshot(self.path)

    def test_two_creators_cannot_overwrite(self):
        _, a = self.store.read()
        _, b = self.store.read()
        self.store.commit(a, {"worker": "one"})
        with self.assertRaises(SnapshotConflict):
            self.store.commit(b, {"worker": "two"})
        self.assertEqual(self.store.read()[0], {"worker": "one"})

    def test_two_process_claims_one_winner(self):
        self.store.commit(None, {"worker": None})
        ctx = multiprocessing.get_context("spawn")
        barrier, results = ctx.Barrier(2), ctx.Queue()
        processes = [ctx.Process(target=writer, args=(self.path, barrier, results, i)) for i in (1, 2)]
        try:
            for p in processes:
                p.start()
            for p in processes:
                p.join(10)
                self.assertEqual(p.exitcode, 0)
            self.assertCountEqual([results.get(timeout=2), results.get(timeout=2)], ["committed", "conflict"])
            self.assertIn(self.store.read()[0]["worker"], (1, 2))
        finally:
            for p in processes:
                if p.is_alive():
                    p.terminate()
                    p.join()
            results.close()

    def test_stale_terminal_write_cannot_replace_new_lease(self):
        old = self.store.commit(None, {"lease": "old"})
        new = self.store.commit(old, {"lease": "new"})
        with self.assertRaises(SnapshotConflict):
            self.store.commit(old, {"state": "done"})
        self.assertEqual(self.store.read(), ({"lease": "new"}, new))

    def test_corrupt_store_is_not_replaced(self):
        rev = self.store.commit(None, {"state": "waiting"})
        self.path.write_text("bad json")
        with self.assertRaises(SnapshotCorrupt):
            self.store.commit(rev, {"state": "done"})
        self.assertEqual(self.path.read_text(), "bad json")

    def test_removed_store_fences_old_writer(self):
        rev = self.store.commit(None, {"state": "waiting"})
        self.path.unlink()
        with self.assertRaises(SnapshotConflict):
            self.store.commit(rev, {"state": "done"})
        self.assertFalse(self.path.exists())

    def test_utf8_character_spans_digest_blocks(self):
        value = "x"*131070 + "🚀"
        revision = self.store.commit(None, value)
        self.assertEqual(self.store.read(), (value, revision))
        self.path.write_bytes(self.path.read_bytes()[:-4])
        with self.assertRaises(SnapshotCorrupt):
            self.store.read()

    def test_streamed_snapshot_is_byte_identical(self):
        data = [{"message": "消息🚀" * 300, "row": i, "nested": [None, False, 1.25]} for i in range(150)]
        expected = (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode()
        rev = self.store.commit(None, data)
        self.assertEqual(self.path.read_bytes(), expected)
        self.assertEqual(rev, hashlib.sha256(expected).hexdigest())
        self.assertEqual(JsonSnapshot(self.path).read(), (data, rev))

    def test_failed_stream_preserves_previous_state(self):
        rev = self.store.commit(None, ["original"])
        with self.assertRaises(TypeError):
            self.store.commit(rev, ["x"*100000, object()])
        self.assertEqual(self.store.read(), (["original"], rev))
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_new_instance_rejects_corrupt_data_even_with_matching_digest(self):
        self.path.write_bytes(b"bad")
        with self.assertRaises(SnapshotCorrupt):
            self.store.commit(hashlib.sha256(b"bad").hexdigest(), [])
        self.assertEqual(self.path.read_bytes(), b"bad")

    def test_private_atomic_snapshot(self):
        rev = self.store.commit(None, {"title": "原始任务"})
        self.assertEqual(self.store.read(), ({"title": "原始任务"}, rev))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
