"""Shape log reconnection, validation and concurrency cases."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

import shape_log as sl


class TestShapeLog(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.shape_path = self.root / "shape.sqlite3"
        self.sconn = sl.open_shape_db(self.shape_path)

    def tearDown(self) -> None:
        self.sconn.close()
        self.tmp.cleanup()

    # -- shape log ------------------------------------------------------

    def test_shape_log_incremental_reconnect_and_sse_format(self) -> None:
        s1 = sl.append_change(self.sconn, shape_key="tasks", op="insert", entity_id="T-1", payload={"status": "queued"})
        s2 = sl.append_change(self.sconn, shape_key="tasks", op="update", entity_id="T-1", payload={"status": "running"})
        s3 = sl.append_change(self.sconn, shape_key="tasks", op="insert", entity_id="T-2", payload={"status": "queued"})
        s4 = sl.append_change(self.sconn, shape_key="tasks", op="update", entity_id="T-1", payload={"status": "done"})
        self.assertEqual([s1, s2, s3, s4], [1, 2, 3, 4])

        b1 = sl.read_since(self.sconn, shape_key="tasks", offset=0, limit=2)
        self.assertFalse(b1["up_to_date"])
        self.assertEqual([c["seq"] for c in b1["changes"]], [1, 2])
        self.assertEqual(b1["next_offset"], 2)

        b2 = sl.read_since(self.sconn, shape_key="tasks", offset=b1["next_offset"], limit=10)
        self.assertTrue(b2["up_to_date"])
        self.assertEqual([c["seq"] for c in b2["changes"]], [3, 4])

        wire = sl.format_sse_events(b2)
        self.assertIn("id: 3\nevent: change\n", wire)
        self.assertIn("id: 4\nevent: up-to-date\n", wire)

    def test_shape_gaps_empty_batch_and_last_event_id(self) -> None:
        # Interleaved shapes: tasks sees global seqs 1 and 3 (gap at 2 is
        # the users row, not data loss).
        sl.append_change(self.sconn, shape_key=" tasks ", op="insert", entity_id=" T-1 ", payload={})
        sl.append_change(self.sconn, shape_key="users", op="insert", entity_id="U-1", payload={})
        sl.append_change(self.sconn, shape_key="tasks", op="update", entity_id="T-1", payload={})

        # Normalization: spaced and unspaced keys read the same rows.
        for key in ("tasks", " tasks "):
            batch = sl.read_since(self.sconn, shape_key=key, offset=0)
            self.assertEqual([c["seq"] for c in batch["changes"]], [1, 3])
            self.assertEqual(batch["shape_key"], "tasks")
            self.assertEqual(batch["changes"][0]["entity_id"], "T-1")

        # Resume via Last-Event-ID: only rows after it.
        offset = sl.parse_last_event_id("1")
        resumed = sl.read_since(self.sconn, shape_key="tasks", offset=offset)
        self.assertEqual([c["seq"] for c in resumed["changes"]], [3])

        # Empty batch at head: offset unchanged, up-to-date, control frame only.
        empty = sl.read_since(self.sconn, shape_key="tasks", offset=3)
        self.assertEqual(empty["changes"], [])
        self.assertEqual(empty["next_offset"], 3)
        self.assertTrue(empty["up_to_date"])
        wire = sl.format_sse_events(empty)
        self.assertEqual(wire.count("event: change"), 0)
        self.assertIn("id: 3\nevent: up-to-date\n", wire)

        self.assertEqual(sl.parse_last_event_id(None), 0)
        self.assertEqual(sl.parse_last_event_id(""), 0)
        self.assertEqual(sl.parse_last_event_id(" 42 "), 42)
        for bad in ("abc", "-1", "1.5", "1;drop"):
            with self.assertRaises(ValueError):
                sl.parse_last_event_id(bad)

    def test_shape_reopen_resume_and_payload_escaping(self) -> None:
        payload = {"note": "第一行\n第二行\t控制", "big": "x" * 5000}
        seq = sl.append_change(self.sconn, shape_key="tasks", op="insert",
                               entity_id="T-9", payload=payload)
        self.sconn.close()
        self.sconn = sl.open_shape_db(self.shape_path)  # true reopen
        batch = sl.read_since(self.sconn, shape_key="tasks",
                              offset=sl.parse_last_event_id(str(seq - 1)))
        self.assertEqual([c["seq"] for c in batch["changes"]], [seq])
        self.assertEqual(batch["changes"][0]["payload"], payload)
        wire = sl.format_sse_events(batch)
        data_lines = [ln for ln in wire.splitlines() if ln.startswith("data: ")]
        # Payload newline/control chars stay escaped: one data line per frame.
        self.assertEqual(len(data_lines), 2)
        self.assertEqual(json.loads(data_lines[0][6:])["payload"], payload)

    def test_shape_concurrent_append_unique_seqs(self) -> None:
        per_thread = 25
        seqs: list[int] = []
        lock = threading.Lock()

        def worker(n: int) -> None:
            conn = sl.open_shape_db(self.shape_path)
            try:
                mine = [
                    sl.append_change(conn, shape_key="tasks", op="insert",
                                     entity_id=f"T-{n}-{i}", payload={"i": i})
                    for i in range(per_thread)
                ]
            finally:
                conn.close()
            with lock:
                seqs.extend(mine)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
            self.assertFalse(t.is_alive())
        self.assertEqual(sorted(seqs), list(range(1, 4 * per_thread + 1)))
        batch = sl.read_since(self.sconn, shape_key="tasks", offset=0, limit=1000)
        self.assertEqual(len(batch["changes"]), 4 * per_thread)

    def test_shape_check_constraints_and_validation(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self.sconn.execute(
                "INSERT INTO shape_log (shape_key, op, entity_id, payload_json, created_at_utc)"
                " VALUES ('tasks', 'upsert', 'T-1', '{}', 'now')"
            )
        with self.assertRaises(ValueError):
            sl.append_change(self.sconn, shape_key="  ", op="insert", entity_id="T-1", payload={})
        with self.assertRaises(ValueError):
            sl.read_since(self.sconn, shape_key="tasks", offset=-1)
