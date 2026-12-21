#!/usr/bin/env python3
"""Durable step journal & awakeables approval suspension (Wave 3 / Step 6).

What this module actually guarantees (single SQLite database file):

- A step is *claimed* before ``fn`` runs: a ``running`` row with an owner
  token and a lease is committed under ``BEGIN IMMEDIATE`` first. Only the
  claim owner executes ``fn``; concurrent callers for the same
  ``(run_id, step_key)`` wait and then return the committed result with
  ``replayed=True``. ``replayed=False`` is returned only by the call that
  actually executed ``fn`` and committed its result.
- Once a step is ``completed``, later calls (including after closing and
  reopening the database) replay the stored result without re-executing
  ``fn``.
- Every attempt of a step receives the *same stable idempotency key*
  (derived from ``(run_id, step_key)``) when ``fn`` accepts one argument;
  zero-argument ``fn`` callables keep working for pure/local work.
- Step state machine: ``running -> completed`` or ``running -> failed``;
  a ``failed`` step may be retried (``failed -> running``), and a
  ``running`` step whose lease expired (owner presumed crashed; a
  heartbeat extends the lease while ``fn`` runs) may be reclaimed.
- Every awakeable state change has an ``awakeable_audit`` row: new
  create/resolve write theirs in the same transaction, and schema
  setup backfills any missing ``created``/``resolved`` rows for legacy
  or previously migrated awakeables (marked ``"backfilled": true``,
  actor ``unknown-legacy`` where the original actor is unknown).

What this module does NOT guarantee:

- Exactly-once external side effects or "no double billing" on its own.
  SQLite cannot roll back an LLM/charge/merge call. If the process
  crashes after the external call succeeded but before the completion
  commit, or ``fn`` raises after a partial side effect, a retry/reclaim
  re-invokes ``fn`` *with the same idempotency key*. ``fn`` and the
  external service MUST deduplicate on that key (or ``fn`` must otherwise
  be idempotent); a non-idempotent ``fn`` that ignores the key can still
  produce duplicate external effects. This is at-least-once invocation
  with at-most-one committed result, not exactly-once execution.
- Authentication/authorization for awakeables. ``actor`` is an asserted
  identity recorded for audit; the calling API layer must authenticate
  the actor and authorize them for the run/tenant/role before calling
  ``resolve_awakeable``. ``expected_run_id`` only binds a resolution to
  the run the caller intended, it is not a permission check.

Each concurrent caller must use its own SQLite connection.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

VALID_DECISIONS = frozenset({"approved", "rejected"})
STEP_STATUSES = frozenset({"running", "completed", "failed"})


class StepInProgressError(TimeoutError):
    """Another owner holds a live lease for this step and waiting timed out."""


class StepOwnershipLostError(RuntimeError):
    """This call's lease was reclaimed before it could commit its result."""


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


def _call_fn(fn: Callable[..., Any], idempotency_key: str) -> Any:
    """Pass the idempotency key if fn accepts an argument, else call fn()."""
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return fn()
    accepts = any(
        p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD,
                   inspect.Parameter.VAR_POSITIONAL)
        for p in params
    )
    return fn(idempotency_key) if accepts else fn()


def _db_file(conn: sqlite3.Connection) -> str | None:
    for row in conn.execute("PRAGMA database_list").fetchall():
        if row[1] == "main" and row[2]:
            return str(row[2])
    return None


class _LeaseHeartbeat:
    """Extend the step lease while fn runs, via a separate connection."""

    def __init__(self, conn: sqlite3.Connection, run_id: str, step_key: str,
                 owner: str, lease_seconds: float) -> None:
        self._path = _db_file(conn)
        self._run_id, self._step_key, self._owner = run_id, step_key, owner
        self._lease = lease_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "_LeaseHeartbeat":
        if self._path is not None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def _run(self) -> None:
        interval = max(0.05, self._lease / 3.0)
        try:
            hb = sqlite3.connect(str(self._path), timeout=10.0, isolation_level=None)
        except sqlite3.Error:
            return
        try:
            hb.execute("PRAGMA busy_timeout=5000;")
            while not self._stop.wait(interval):
                try:
                    hb.execute(
                        """
                        UPDATE durable_steps SET lease_expires_at_epoch = ?, updated_at_utc = ?
                        WHERE run_id = ? AND step_key = ? AND status = 'running'
                          AND owner_token = ?
                        """,
                        (time.time() + self._lease, _utc_now(),
                         self._run_id, self._step_key, self._owner),
                    )
                except sqlite3.Error:
                    pass
        finally:
            hb.close()


def run_durable_step(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    step_key: str,
    fn: Callable[..., Any],
    wait_timeout_seconds: float = 30.0,
    lease_seconds: float = 30.0,
    poll_interval_seconds: float = 0.05,
) -> tuple[Any, bool]:
    """Run a step under a durable claim. Returns ``(result, replayed)``.

    ``fn`` may accept one argument, the stable idempotency key for this
    ``(run_id, step_key)``; external side effects must deduplicate on it
    (see module docstring for the exact guarantee boundary). Concurrent
    callers wait up to ``wait_timeout_seconds`` for the owner to finish,
    then replay its committed result; on timeout they raise
    :class:`StepInProgressError` without executing ``fn``. If ``fn``
    raises, the step is marked ``failed`` and the exception propagates;
    a later call retries with the same idempotency key.
    """
    run_id = _norm(run_id, "run_id")
    step_key = _norm(step_key, "step_key")
    if wait_timeout_seconds < 0 or lease_seconds <= 0 or poll_interval_seconds <= 0:
        raise ValueError("wait_timeout_seconds must be >= 0; lease/poll must be > 0")
    key = idempotency_key_for(run_id, step_key)
    deadline = time.monotonic() + wait_timeout_seconds

    while True:
        owner = uuid.uuid4().hex
        now_epoch = time.time()
        now = _utc_now()
        claimed = False
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT * FROM durable_steps WHERE run_id = ? AND step_key = ?",
                (run_id, step_key),
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO durable_steps
                        (run_id, step_key, status, result_json, error_text, idempotency_key,
                         owner_token, attempts, started_at_utc, lease_expires_at_epoch,
                         completed_at_utc, updated_at_utc)
                    VALUES (?, ?, 'running', NULL, NULL, ?, ?, 1, ?, ?, NULL, ?)
                    """,
                    (run_id, step_key, key, owner, now, now_epoch + lease_seconds, now),
                )
                claimed = True
            elif row["status"] == "completed":
                result = json.loads(row["result_json"])
                conn.execute("COMMIT")
                return result, True
            elif row["status"] == "failed" or (
                row["status"] == "running"
                and float(row["lease_expires_at_epoch"] or 0) <= now_epoch
            ):
                # Retry a failed step, or reclaim one whose owner is
                # presumed crashed. Same idempotency key either way.
                conn.execute(
                    """
                    UPDATE durable_steps
                    SET status = 'running', result_json = NULL, error_text = NULL,
                        owner_token = ?, attempts = attempts + 1, started_at_utc = ?,
                        lease_expires_at_epoch = ?, completed_at_utc = NULL,
                        updated_at_utc = ?
                    WHERE run_id = ? AND step_key = ?
                    """,
                    (owner, now, now_epoch + lease_seconds, now, run_id, step_key),
                )
                claimed = True
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

        if claimed:
            break
        # Another owner holds a live lease: wait, never execute fn here.
        if time.monotonic() >= deadline:
            raise StepInProgressError(
                f"step {run_id}/{step_key} is running under another owner; "
                f"waited {wait_timeout_seconds}s without a committed result"
            )
        time.sleep(min(poll_interval_seconds, max(0.0, deadline - time.monotonic())))

    try:
        with _LeaseHeartbeat(conn, run_id, step_key, owner, lease_seconds):
            result = _call_fn(fn, key)
        encoded = json.dumps(result, ensure_ascii=False, sort_keys=True)
    except Exception as exc:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """
                UPDATE durable_steps
                SET status = 'failed', error_text = ?, lease_expires_at_epoch = NULL,
                    updated_at_utc = ?
                WHERE run_id = ? AND step_key = ? AND status = 'running'
                  AND owner_token = ?
                """,
                (f"{type(exc).__name__}: {exc}", _utc_now(), run_id, step_key, owner),
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        raise

    now = _utc_now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            """
            UPDATE durable_steps
            SET status = 'completed', result_json = ?, error_text = NULL,
                lease_expires_at_epoch = NULL, completed_at_utc = ?, updated_at_utc = ?
            WHERE run_id = ? AND step_key = ? AND status = 'running' AND owner_token = ?
            """,
            (encoded, now, now, run_id, step_key, owner),
        )
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            raise StepOwnershipLostError(
                f"step {run_id}/{step_key} lease was reclaimed before completion "
                "could commit; the external effect, if any, must be reconciled "
                f"via idempotency key {key}"
            )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return result, False


def create_awakeable(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    awakeable_key: str,
    prompt_summary: str,
    actor: str,
) -> dict[str, Any]:
    """Idempotently create or fetch a human-approval suspension gate.

    ``actor`` is the asserted creator identity, recorded in the audit
    table; authorizing the actor is the calling layer's job.
    """
    run_id = _norm(run_id, "run_id")
    awakeable_key = _norm(awakeable_key, "awakeable_key")
    prompt_summary = _norm(prompt_summary, "prompt_summary")
    actor = _norm(actor, "actor")
    now = _utc_now()
    aid = f"awk-{uuid.uuid4().hex[:16]}"
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT * FROM awakeables WHERE run_id = ? AND awakeable_key = ?",
            (run_id, awakeable_key),
        ).fetchone()
        if row is not None:
            conn.execute("COMMIT")
            return _row_to_dict(row)
        conn.execute(
            """
            INSERT INTO awakeables
                (awakeable_id, run_id, awakeable_key, prompt_summary, status,
                 created_by, created_at_utc)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (aid, run_id, awakeable_key, prompt_summary, actor, now),
        )
        conn.execute(
            """
            INSERT INTO awakeable_audit
                (awakeable_id, actor, action, decision, detail_json, created_at_utc)
            VALUES (?, ?, 'created', '', ?, ?)
            """,
            (aid, actor, json.dumps({"run_id": run_id, "awakeable_key": awakeable_key},
                                     ensure_ascii=False, sort_keys=True), now),
        )
        row = conn.execute("SELECT * FROM awakeables WHERE awakeable_id = ?", (aid,)).fetchone()
        conn.execute("COMMIT")
        return _row_to_dict(row)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def resolve_awakeable(
    conn: sqlite3.Connection,
    *,
    awakeable_id: str,
    decision: str,
    actor: str,
    expected_run_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve a pending awakeable exactly once (fail-closed on double-resolve).

    ``actor`` (asserted identity, audited) is required; the caller must
    have authenticated/authorized them. ``expected_run_id``, when given,
    must match the awakeable's run or nothing is changed.
    """
    awakeable_id = _norm(awakeable_id, "awakeable_id")
    actor = _norm(actor, "actor")
    decision = _norm(decision, "decision").lower()
    if decision not in VALID_DECISIONS:
        raise ValueError(f"decision must be one of {sorted(VALID_DECISIONS)}, got {decision!r}")
    if expected_run_id is not None:
        expected_run_id = _norm(expected_run_id, "expected_run_id")
    if payload is not None and not isinstance(payload, dict):
        raise ValueError("payload must be a dict or None")
    now = _utc_now()
    data = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT * FROM awakeables WHERE awakeable_id = ?", (awakeable_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"awakeable not found: {awakeable_id}")
        if expected_run_id is not None and row["run_id"] != expected_run_id:
            raise ValueError(
                f"awakeable {awakeable_id} belongs to run {row['run_id']!r}, "
                f"not expected run {expected_run_id!r}; refusing to resolve"
            )
        if row["status"] != "pending":
            raise ValueError(f"awakeable {awakeable_id} already resolved as {row['decision']!r}")
        cur = conn.execute(
            """
            UPDATE awakeables
            SET status = 'resolved', decision = ?, payload_json = ?,
                resolved_by = ?, resolved_at_utc = ?
            WHERE awakeable_id = ? AND status = 'pending'
            """,
            (decision, data, actor, now, awakeable_id),
        )
        if cur.rowcount != 1:
            raise ValueError(f"awakeable {awakeable_id} was resolved concurrently")
        conn.execute(
            """
            INSERT INTO awakeable_audit
                (awakeable_id, actor, action, decision, detail_json, created_at_utc)
            VALUES (?, ?, 'resolved', ?, ?, ?)
            """,
            (awakeable_id, actor, decision,
             json.dumps({"run_id": row["run_id"]}, ensure_ascii=False, sort_keys=True), now),
        )
        updated = conn.execute(
            "SELECT * FROM awakeables WHERE awakeable_id = ?", (awakeable_id,)
        ).fetchone()
        conn.execute("COMMIT")
        return _row_to_dict(updated)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["payload"] = json.loads(d.pop("payload_json"))
    return d
