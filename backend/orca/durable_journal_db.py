"""Durable journal connection setup, identity rules, migrations and audit repair."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_DECISIONS = frozenset({"approved", "rejected"})
STEP_STATUSES = frozenset({"running", "completed", "failed"})


_DURABLE_STEPS_DDL = """
CREATE TABLE {name} (
    run_id TEXT NOT NULL CHECK (length(trim(run_id)) > 0),
    step_key TEXT NOT NULL CHECK (length(trim(step_key)) > 0),
    status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
    result_json TEXT,
    error_text TEXT,
    idempotency_key TEXT NOT NULL UNIQUE CHECK (length(trim(idempotency_key)) > 0),
    owner_token TEXT,
    attempts INTEGER NOT NULL DEFAULT 1 CHECK (attempts >= 1),
    started_at_utc TEXT NOT NULL,
    lease_expires_at_epoch REAL,
    completed_at_utc TEXT,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (run_id, step_key),
    CHECK (
        (status = 'running' AND result_json IS NULL AND completed_at_utc IS NULL
            AND owner_token IS NOT NULL AND lease_expires_at_epoch IS NOT NULL)
        OR (status = 'completed' AND result_json IS NOT NULL
            AND completed_at_utc IS NOT NULL AND error_text IS NULL)
        OR (status = 'failed' AND result_json IS NULL
            AND completed_at_utc IS NULL AND error_text IS NOT NULL)
    )
)
"""

_AWAKEABLES_DDL = """
CREATE TABLE {name} (
    awakeable_id TEXT PRIMARY KEY CHECK (length(trim(awakeable_id)) > 0),
    run_id TEXT NOT NULL CHECK (length(trim(run_id)) > 0),
    awakeable_key TEXT NOT NULL CHECK (length(trim(awakeable_key)) > 0),
    prompt_summary TEXT NOT NULL CHECK (length(trim(prompt_summary)) > 0),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'resolved')),
    decision TEXT NOT NULL DEFAULT '' CHECK (decision IN ('', 'approved', 'rejected')),
    payload_json TEXT NOT NULL DEFAULT '{{}}',
    created_by TEXT NOT NULL CHECK (length(trim(created_by)) > 0),
    created_at_utc TEXT NOT NULL,
    resolved_by TEXT,
    resolved_at_utc TEXT,
    UNIQUE (run_id, awakeable_key),
    CHECK (
        (status = 'pending' AND decision = '' AND resolved_at_utc IS NULL
            AND resolved_by IS NULL)
        OR (status = 'resolved' AND decision IN ('approved', 'rejected')
            AND resolved_at_utc IS NOT NULL
            AND resolved_by IS NOT NULL AND length(trim(resolved_by)) > 0)
    )
)
"""

_AUDIT_DDL = """
CREATE TABLE IF NOT EXISTS awakeable_audit (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    awakeable_id TEXT NOT NULL,
    actor TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    action TEXT NOT NULL CHECK (action IN ('created', 'resolved')),
    decision TEXT NOT NULL DEFAULT '' CHECK (decision IN ('', 'approved', 'rejected')),
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at_utc TEXT NOT NULL
)
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _norm(value: Any, name: str) -> str:
    """Normalize an identifier once at the boundary: str, stripped, non-empty.

    The normalized value is what gets stored and queried everywhere, so
    ``" tasks "`` and ``"tasks"`` are the same key on write and read.
    """
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string, got {type(value).__name__}")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def idempotency_key_for(run_id: str, step_key: str) -> str:
    """Stable idempotency key for a step; identical across retries/reclaims."""
    run_id = _norm(run_id, "run_id")
    step_key = _norm(step_key, "step_key")
    digest = hashlib.sha256(
        json.dumps([run_id, step_key], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return f"ds:{digest}"


def open_journal_db(db_path: str | Path) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    conn.execute("PRAGMA synchronous=FULL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    _ensure_schema(conn)
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """Create current schema, migrating pre-state-machine tables in place."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not _columns(conn, "durable_steps"):
            conn.execute(_DURABLE_STEPS_DDL.format(name="durable_steps"))
        elif "status" not in _columns(conn, "durable_steps"):
            legacy = conn.execute(
                "SELECT run_id, step_key, result_json, completed_at_utc FROM durable_steps"
            ).fetchall()
            conn.execute(_DURABLE_STEPS_DDL.format(name="durable_steps_new"))
            for row in legacy:
                run_id, step_key = str(row[0]).strip(), str(row[1]).strip()
                conn.execute(
                    """
                    INSERT INTO durable_steps_new
                        (run_id, step_key, status, result_json, error_text, idempotency_key,
                         owner_token, attempts, started_at_utc, lease_expires_at_epoch,
                         completed_at_utc, updated_at_utc)
                    VALUES (?, ?, 'completed', ?, NULL, ?, NULL, 1, ?, NULL, ?, ?)
                    """,
                    (run_id, step_key, row[2], idempotency_key_for(run_id, step_key),
                     row[3], row[3], row[3]),
                )
            conn.execute("DROP TABLE durable_steps")
            conn.execute("ALTER TABLE durable_steps_new RENAME TO durable_steps")

        if not _columns(conn, "awakeables"):
            conn.execute(_AWAKEABLES_DDL.format(name="awakeables"))
        elif "resolved_by" not in _columns(conn, "awakeables"):
            legacy = conn.execute("SELECT * FROM awakeables").fetchall()
            conn.execute(_AWAKEABLES_DDL.format(name="awakeables_new"))
            for row in legacy:
                d = dict(row)
                resolved = d.get("status") == "resolved" and d.get("decision") in VALID_DECISIONS
                conn.execute(
                    """
                    INSERT INTO awakeables_new
                        (awakeable_id, run_id, awakeable_key, prompt_summary, status, decision,
                         payload_json, created_by, created_at_utc, resolved_by, resolved_at_utc)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'unknown-legacy', ?, ?, ?)
                    """,
                    (
                        str(d["awakeable_id"]).strip(), str(d["run_id"]).strip(),
                        str(d["awakeable_key"]).strip(),
                        str(d["prompt_summary"]).strip() or "(legacy prompt)",
                        "resolved" if resolved else "pending",
                        d["decision"] if resolved else "",
                        d.get("payload_json") or "{}",
                        d["created_at_utc"],
                        "unknown-legacy" if resolved else None,
                        (d.get("resolved_at_utc") or d["created_at_utc"]) if resolved else None,
                    ),
                )
            conn.execute("DROP TABLE awakeables")
            conn.execute("ALTER TABLE awakeables_new RENAME TO awakeables")

        conn.execute(_AUDIT_DDL)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_awakeable_audit_awakeable "
            "ON awakeable_audit (awakeable_id, action)"
        )
        _backfill_awakeable_audit(conn)
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _backfill_awakeable_audit(conn: sqlite3.Connection) -> None:
    """Backfill missing created/resolved audit rows, inside the schema txn.

    Covers legacy rows migrated above (``created_by``/``resolved_by`` are
    ``unknown-legacy``) and databases already migrated by an earlier
    version that wrote no audit rows for them. Idempotent: a row that
    already has an audit entry for an action is left untouched, so
    reopening the database never duplicates audit history. Backfilled
    rows are marked ``"backfilled": true`` in ``detail_json`` and carry
    the state row's own actor/timestamps; they do not pretend to be the
    original contemporaneous audit record. A pending awakeable gets only
    a ``created`` row; a resolved one gets ``created`` then ``resolved``.
    """
    rows = conn.execute(
        """
        SELECT a.awakeable_id, a.run_id, a.awakeable_key, a.status, a.decision,
               a.created_by, a.created_at_utc, a.resolved_by, a.resolved_at_utc
        FROM awakeables a
        WHERE NOT EXISTS (
                SELECT 1 FROM awakeable_audit au
                WHERE au.awakeable_id = a.awakeable_id AND au.action = 'created')
           OR (a.status = 'resolved' AND NOT EXISTS (
                SELECT 1 FROM awakeable_audit au
                WHERE au.awakeable_id = a.awakeable_id AND au.action = 'resolved'))
        ORDER BY a.created_at_utc, a.awakeable_id
        """
    ).fetchall()
    for row in rows:
        (aid, run_id, awakeable_key, status, decision,
         created_by, created_at, resolved_by, resolved_at) = row
        existing = {
            str(r[0])
            for r in conn.execute(
                "SELECT action FROM awakeable_audit WHERE awakeable_id = ?", (aid,)
            ).fetchall()
        }
        if "created" not in existing:
            conn.execute(
                """
                INSERT INTO awakeable_audit
                    (awakeable_id, actor, action, decision, detail_json, created_at_utc)
                VALUES (?, ?, 'created', '', ?, ?)
                """,
                (aid, created_by,
                 json.dumps({"run_id": run_id, "awakeable_key": awakeable_key,
                             "backfilled": True},
                            ensure_ascii=False, sort_keys=True),
                 created_at),
            )
        if status == "resolved" and "resolved" not in existing:
            conn.execute(
                """
                INSERT INTO awakeable_audit
                    (awakeable_id, actor, action, decision, detail_json, created_at_utc)
                VALUES (?, ?, 'resolved', ?, ?, ?)
                """,
                (aid, resolved_by, decision,
                 json.dumps({"run_id": run_id, "backfilled": True},
                            ensure_ascii=False, sort_keys=True),
                 resolved_at),
            )
