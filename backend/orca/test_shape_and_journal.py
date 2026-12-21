#!/usr/bin/env python3
"""Unit tests for shape_log.py and durable_journal.py (Wave 3 / Step 6).

Restart tests really close and reopen the database file; concurrency
tests use one connection per thread against the same file.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import durable_journal as dj  # noqa: E402
import shape_log as sl  # noqa: E402


class TestShapeAndJournal(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.shape_path = self.root / "shape.sqlite3"
        self.journal_path = self.root / "journal.sqlite3"
        self.sconn = sl.open_shape_db(self.shape_path)
        self.jconn = dj.open_journal_db(self.journal_path)

    def tearDown(self) -> None:
        self.sconn.close()
        self.jconn.close()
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

    # -- durable steps ----------------------------------------------------

    def test_durable_replay_after_true_restart_and_awakeable(self) -> None:
        calls = {"step1": 0, "step2": 0, "step3": 0}

        def make(name: str, value: object):
            def fn(_key: str) -> object:
                calls[name] += 1
                return value
            return fn

        def run_workflow(conn: sqlite3.Connection) -> dict[str, object]:
            r1, rep1 = dj.run_durable_step(conn, run_id="R-9", step_key="draft_patch",
                                           fn=make("step1", {"patch": "p1"}))
            r2, rep2 = dj.run_durable_step(conn, run_id="R-9", step_key="run_verifier",
                                           fn=make("step2", {"verdict": "PASS"}))
            gate = dj.create_awakeable(conn, run_id="R-9", awakeable_key="merge_approval",
                                       prompt_summary="Approve merge to main?", actor="muse")
            if gate["status"] == "pending":
                return {"state": "suspended", "awakeable_id": gate["awakeable_id"],
                        "r1": r1, "r2": r2, "replayed": (rep1, rep2)}
            r3, _ = dj.run_durable_step(conn, run_id="R-9", step_key="merge_main",
                                        fn=make("step3", {"merged": gate["decision"] == "approved"}))
            return {"state": "completed", "r3": r3, "replayed": (rep1, rep2)}

        out1 = run_workflow(self.jconn)
        self.assertEqual(out1["state"], "suspended")
        self.assertEqual(out1["replayed"], (False, False))
        self.assertEqual(calls, {"step1": 1, "step2": 1, "step3": 0})

        # True restart: close the connection, reopen the same file.
        self.jconn.close()
        self.jconn = dj.open_journal_db(self.journal_path)
        aid = str(out1["awakeable_id"])
        resolved = dj.resolve_awakeable(self.jconn, awakeable_id=f" {aid} ",
                                        decision=" Approved ", actor="xingbu",
                                        expected_run_id="R-9", payload={"by": "user"})
        self.assertEqual(resolved["resolved_by"], "xingbu")
        with self.assertRaises(ValueError):  # double-resolve fails closed
            dj.resolve_awakeable(self.jconn, awakeable_id=aid, decision="rejected", actor="xingbu")

        self.jconn.close()
        self.jconn = dj.open_journal_db(self.journal_path)
        out2 = run_workflow(self.jconn)
        self.assertEqual(out2["state"], "completed")
        self.assertEqual(out2["r3"], {"merged": True})
        self.assertEqual(out2["replayed"], (True, True))  # replayed, not re-run
        self.assertEqual(calls, {"step1": 1, "step2": 1, "step3": 1})

        audit = self.jconn.execute(
            "SELECT actor, action, decision FROM awakeable_audit ORDER BY audit_id"
        ).fetchall()
        self.assertEqual([tuple(r) for r in audit],
                         [("muse", "created", ""), ("xingbu", "resolved", "approved")])

    def test_concurrent_same_step_executes_once(self) -> None:
        calls = {"n": 0}
        lock = threading.Lock()
        results: list[tuple[object, bool]] = []

        def fn(key: str) -> dict[str, str]:
            with lock:
                calls["n"] += 1
            time.sleep(0.4)  # hold the claim while the other caller waits
            return {"key": key}

        def worker() -> None:
            conn = dj.open_journal_db(self.journal_path)
            try:
                results.append(dj.run_durable_step(
                    conn, run_id=" R-1 ", step_key=" charge ", fn=fn,
                    wait_timeout_seconds=10))
            finally:
                conn.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive())

        self.assertEqual(calls["n"], 1)  # fn executed exactly once here
        self.assertEqual(sorted(rep for _, rep in results), [False, True])
        self.assertEqual(results[0][0], results[1][0])
        self.assertEqual(results[0][0]["key"], dj.idempotency_key_for("R-1", "charge"))
        # Normalized identity: unspaced lookup replays the same step.
        again, replayed = dj.run_durable_step(self.jconn, run_id="R-1", step_key="charge",
                                              fn=lambda key: {"key": "other"})
        self.assertTrue(replayed)
        self.assertEqual(again, results[0][0])

    def test_failed_step_retries_with_same_idempotency_key(self) -> None:
        # Simulate "external effect happened, then crash before commit":
        # the effect is keyed by the idempotency key, so the retry must
        # not create a second effect.
        effects: dict[str, str] = {}
        seen_keys: list[str] = []

        def flaky(key: str) -> dict[str, str]:
            seen_keys.append(key)
            if key not in effects:
                effects[key] = "charged-once"
                raise RuntimeError("crash after external call, before commit")
            return {"receipt": effects[key]}

        with self.assertRaises(RuntimeError):
            dj.run_durable_step(self.jconn, run_id="R-2", step_key="pay", fn=flaky)
        row = self.jconn.execute(
            "SELECT status, attempts FROM durable_steps WHERE run_id='R-2' AND step_key='pay'"
        ).fetchone()
        self.assertEqual(tuple(row), ("failed", 1))

        result, replayed = dj.run_durable_step(self.jconn, run_id="R-2", step_key="pay", fn=flaky)
        self.assertFalse(replayed)
        self.assertEqual(result, {"receipt": "charged-once"})
        self.assertEqual(len(effects), 1)
        self.assertEqual(seen_keys[0], seen_keys[1])
        row = self.jconn.execute(
            "SELECT status, attempts FROM durable_steps WHERE run_id='R-2' AND step_key='pay'"
        ).fetchone()
        self.assertEqual(tuple(row), ("completed", 2))

    def test_live_lease_blocks_and_expired_lease_reclaims(self) -> None:
        key = dj.idempotency_key_for("R-3", "slow")
        now = time.time()
        self.jconn.execute(
            """
            INSERT INTO durable_steps (run_id, step_key, status, idempotency_key,
                owner_token, attempts, started_at_utc, lease_expires_at_epoch, updated_at_utc)
            VALUES ('R-3', 'slow', 'running', ?, 'other-owner', 1, 't', ?, 't')
            """, (key, now + 60))
        calls = {"n": 0}

        def fn(_key: str) -> str:
            calls["n"] += 1
            return "done"

        with self.assertRaises(dj.StepInProgressError):
            dj.run_durable_step(self.jconn, run_id="R-3", step_key="slow", fn=fn,
                                wait_timeout_seconds=0.2)
        self.assertEqual(calls["n"], 0)  # waiter never executes fn

        # Owner presumed crashed: expire the lease, reclaim re-executes
        # with the same idempotency key.
        self.jconn.execute(
            "UPDATE durable_steps SET lease_expires_at_epoch = ? WHERE run_id='R-3'",
            (now - 1,))
        seen: list[str] = []
        result, replayed = dj.run_durable_step(
            self.jconn, run_id="R-3", step_key="slow",
            fn=lambda k: seen.append(k) or "done")
        self.assertEqual((result, replayed), ("done", False))
        self.assertEqual(seen, [key])

    def test_heartbeat_keeps_long_step_from_reclaim_and_zero_arg_fn(self) -> None:
        # Zero-argument fn keeps working (pure/local steps).
        result, replayed = dj.run_durable_step(
            self.jconn, run_id="R-4", step_key="pure", fn=lambda: {"v": 1})
        self.assertEqual((result, replayed), ({"v": 1}, False))

        calls = {"n": 0}
        results: list[tuple[object, bool]] = []

        def slow(_key: str) -> str:
            calls["n"] += 1
            time.sleep(1.2)  # far beyond the 0.3s lease; heartbeat must hold it
            return "slow-done"

        def worker() -> None:
            conn = dj.open_journal_db(self.journal_path)
            try:
                results.append(dj.run_durable_step(
                    conn, run_id="R-4", step_key="slow", fn=slow,
                    wait_timeout_seconds=10, lease_seconds=0.3))
            finally:
                conn.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive())
        self.assertEqual(calls["n"], 1)
        self.assertEqual(sorted(rep for _, rep in results), [False, True])

    def test_journal_check_constraints(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):  # bogus step status
            self.jconn.execute(
                "INSERT INTO durable_steps (run_id, step_key, status, idempotency_key,"
                " attempts, started_at_utc, updated_at_utc)"
                " VALUES ('R', 's', 'done', 'k1', 1, 't', 't')")
        with self.assertRaises(sqlite3.IntegrityError):  # completed without result
            self.jconn.execute(
                "INSERT INTO durable_steps (run_id, step_key, status, idempotency_key,"
                " attempts, started_at_utc, completed_at_utc, updated_at_utc)"
                " VALUES ('R', 's', 'completed', 'k2', 1, 't', 't', 't')")
        with self.assertRaises(sqlite3.IntegrityError):  # pending but decided
            self.jconn.execute(
                "INSERT INTO awakeables (awakeable_id, run_id, awakeable_key, prompt_summary,"
                " status, decision, created_by, created_at_utc)"
                " VALUES ('a1', 'R', 'k', 'p', 'pending', 'approved', 'x', 't')")
        with self.assertRaises(sqlite3.IntegrityError):  # resolved without resolver
            self.jconn.execute(
                "INSERT INTO awakeables (awakeable_id, run_id, awakeable_key, prompt_summary,"
                " status, decision, created_by, created_at_utc, resolved_at_utc)"
                " VALUES ('a2', 'R', 'k', 'p', 'resolved', 'approved', 'x', 't', 't')")

    # -- awakeables ---------------------------------------------------------

    def test_awakeable_validation_and_run_binding(self) -> None:
        gate = dj.create_awakeable(self.jconn, run_id=" R-5 ", awakeable_key=" gate ",
                                   prompt_summary=" ok? ", actor=" muse ")
        self.assertEqual((gate["run_id"], gate["awakeable_key"], gate["created_by"]),
                         ("R-5", "gate", "muse"))
        again = dj.create_awakeable(self.jconn, run_id="R-5", awakeable_key="gate",
                                    prompt_summary="different", actor="other")
        self.assertEqual(again["awakeable_id"], gate["awakeable_id"])

        with self.assertRaises(ValueError):  # actor required (audit identity)
            dj.resolve_awakeable(self.jconn, awakeable_id=gate["awakeable_id"],
                                 decision="approved", actor="  ")
        with self.assertRaises(ValueError):  # wrong run: nothing changes
            dj.resolve_awakeable(self.jconn, awakeable_id=gate["awakeable_id"],
                                 decision="approved", actor="xingbu", expected_run_id="R-OTHER")
        with self.assertRaises(ValueError):  # bad decision
            dj.resolve_awakeable(self.jconn, awakeable_id=gate["awakeable_id"],
                                 decision="maybe", actor="xingbu")
        with self.assertRaises(KeyError):
            dj.resolve_awakeable(self.jconn, awakeable_id="awk-nope",
                                 decision="approved", actor="xingbu")
        row = self.jconn.execute("SELECT status FROM awakeables WHERE awakeable_id = ?",
                                 (gate["awakeable_id"],)).fetchone()
        self.assertEqual(row[0], "pending")

    def test_concurrent_awakeable_create_and_resolve(self) -> None:
        created: list[str] = []

        def creator() -> None:
            conn = dj.open_journal_db(self.journal_path)
            try:
                gate = dj.create_awakeable(conn, run_id="R-6", awakeable_key="gate",
                                           prompt_summary="ok?", actor="muse")
                created.append(gate["awakeable_id"])
            finally:
                conn.close()

        threads = [threading.Thread(target=creator) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
        self.assertEqual(len(set(created)), 1)
        aid = created[0]

        outcomes: list[str] = []

        def resolver(actor: str) -> None:
            conn = dj.open_journal_db(self.journal_path)
            try:
                dj.resolve_awakeable(conn, awakeable_id=aid, decision="approved",
                                     actor=actor, expected_run_id="R-6")
                outcomes.append(f"ok:{actor}")
            except ValueError:
                outcomes.append(f"rejected:{actor}")
            finally:
                conn.close()

        threads = [threading.Thread(target=resolver, args=(a,)) for a in ("alice", "bob")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive())
        self.assertEqual(sorted(o.split(":")[0] for o in outcomes), ["ok", "rejected"])
        audit = self.jconn.execute(
            "SELECT actor FROM awakeable_audit WHERE action = 'resolved'").fetchall()
        self.assertEqual(len(audit), 1)  # exactly one resolution audited
        winner = [o for o in outcomes if o.startswith("ok:")][0].split(":")[1]
        self.assertEqual(audit[0][0], winner)

    def test_legacy_schema_migrates(self) -> None:
        legacy_path = self.root / "legacy.sqlite3"
        raw = sqlite3.connect(str(legacy_path))
        raw.executescript(
            """
            CREATE TABLE durable_steps (run_id TEXT NOT NULL, step_key TEXT NOT NULL,
                result_json TEXT NOT NULL, completed_at_utc TEXT NOT NULL,
                PRIMARY KEY (run_id, step_key));
            INSERT INTO durable_steps VALUES ('R-7', 'old', '{"v": 1}', '2026-01-01T00:00:00Z');
            CREATE TABLE awakeables (awakeable_id TEXT PRIMARY KEY, run_id TEXT NOT NULL,
                awakeable_key TEXT NOT NULL, prompt_summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', decision TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}', created_at_utc TEXT NOT NULL,
                resolved_at_utc TEXT, UNIQUE (run_id, awakeable_key));
            INSERT INTO awakeables VALUES ('awk-old', 'R-7', 'gate', 'ok?', 'resolved',
                'approved', '{}', '2026-01-01T00:00:00Z', '2026-01-01T01:00:00Z');
            INSERT INTO awakeables VALUES ('awk-pending', 'R-7', 'gate2', 'ok2?', 'pending',
                '', '{}', '2026-01-02T00:00:00Z', NULL);
            """
        )
        raw.commit()
        raw.close()
        conn = dj.open_journal_db(legacy_path)
        try:
            result, replayed = dj.run_durable_step(
                conn, run_id="R-7", step_key="old", fn=lambda key: {"v": 2})
            self.assertEqual((result, replayed), ({"v": 1}, True))
            gate = dj.create_awakeable(conn, run_id="R-7", awakeable_key="gate",
                                       prompt_summary="ok?", actor="muse")
            self.assertEqual(gate["status"], "resolved")
            self.assertEqual(gate["resolved_by"], "unknown-legacy")
            # Migration must backfill audit history, not just state:
            # resolved legacy row -> created + resolved, pending -> created only.
            audit = conn.execute(
                "SELECT awakeable_id, actor, action, decision, detail_json, created_at_utc"
                " FROM awakeable_audit ORDER BY audit_id").fetchall()
            self.assertEqual(
                [(r[0], r[1], r[2], r[3], r[5]) for r in audit],
                [("awk-old", "unknown-legacy", "created", "", "2026-01-01T00:00:00Z"),
                 ("awk-old", "unknown-legacy", "resolved", "approved",
                  "2026-01-01T01:00:00Z"),
                 ("awk-pending", "unknown-legacy", "created", "",
                  "2026-01-02T00:00:00Z")])
            for r in audit:  # synthetic rows are marked, not passed off as originals
                self.assertTrue(json.loads(r[4])["backfilled"])
            self.assertEqual(json.loads(audit[0][4])["run_id"], "R-7")
        finally:
            conn.close()
        # Reopening must not duplicate the backfilled audit rows.
        conn = dj.open_journal_db(legacy_path)
        try:
            count = conn.execute("SELECT COUNT(*) FROM awakeable_audit").fetchone()[0]
            self.assertEqual(count, 3)
        finally:
            conn.close()

    def test_audit_backfill_repairs_previously_migrated_db(self) -> None:
        # A DB migrated by the earlier version has new-schema awakeables
        # (resolved_by='unknown-legacy') but an empty audit table; opening
        # it must repair the missing created/resolved audit rows once.
        path = self.root / "premigrated.sqlite3"
        conn = dj.open_journal_db(path)
        gate = dj.create_awakeable(conn, run_id="R-8", awakeable_key="gate",
                                   prompt_summary="ok?", actor="alice")
        dj.resolve_awakeable(conn, awakeable_id=gate["awakeable_id"],
                             decision="rejected", actor="bob", expected_run_id="R-8")
        conn.execute("DELETE FROM awakeable_audit")  # simulate the old gap
        conn.close()
        for expected in (2, 2):  # repaired on first reopen, stable on second
            conn = dj.open_journal_db(path)
            try:
                audit = conn.execute(
                    "SELECT actor, action, decision, detail_json FROM awakeable_audit"
                    " ORDER BY audit_id").fetchall()
                self.assertEqual(len(audit), expected)
                self.assertEqual([(r[0], r[1], r[2]) for r in audit],
                                 [("alice", "created", ""), ("bob", "resolved", "rejected")])
                self.assertTrue(all(json.loads(r[3])["backfilled"] for r in audit))
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
