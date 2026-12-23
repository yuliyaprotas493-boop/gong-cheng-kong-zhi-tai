#!/usr/bin/env python3
"""Unit tests for shape_log.py and durable_journal.py (Wave 3 / Step 6).

Restart tests really close and reopen the database file; concurrency
tests use one connection per thread against the same file.
"""
from __future__ import annotations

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
from journal_migration_cases import TestJournalMigration
from shape_log_cases import TestShapeLog


class TestShapeAndJournal(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.journal_path = self.root / "journal.sqlite3"
        self.jconn = dj.open_journal_db(self.journal_path)

    def tearDown(self) -> None:
        self.jconn.close()
        self.tmp.cleanup()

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

    def test_heartbeat_reports_only_first_failure_and_retries_without_disclosing_data(self):
        from unittest.mock import Mock, patch

        beat = dj._LeaseHeartbeat(self.jconn, "secret-run", "secret-step", "secret-owner", 0.3)
        beat._stop = Mock()
        beat._stop.wait.side_effect = [False, False, False, True]
        busy = sqlite3.OperationalError("private SQL text")
        connection = Mock()
        connection.execute.side_effect = [None, busy, busy, None]
        with patch.object(dj.sqlite3, "connect", return_value=connection), self.assertLogs(dj.__name__) as logs:
            beat._run()
        self.assertEqual(connection.execute.call_count, 4)
        connection.close.assert_called_once()
        self.assertEqual(len(logs.output), 1)
        self.assertIn("OperationalError", logs.output[0])
        self.assertNotIn("secret", logs.output[0])
        self.assertNotIn("private", logs.output[0])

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


if __name__ == "__main__":
    unittest.main()
