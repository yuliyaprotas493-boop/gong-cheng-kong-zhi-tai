"""Migration and audit repair tests for test_shape_and_journal."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import durable_journal as dj


class TestJournalMigration(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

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
