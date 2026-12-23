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

import inspect
import json
import logging
import sqlite3
import threading
import time
import uuid
from typing import Any, Callable

if __package__:
    from .durable_awakeables import create_awakeable, resolve_awakeable
    from .durable_journal_db import (
        STEP_STATUSES, VALID_DECISIONS, _norm, _utc_now, idempotency_key_for, open_journal_db,
    )
else:
    from durable_awakeables import create_awakeable, resolve_awakeable
    from durable_journal_db import (
        STEP_STATUSES, VALID_DECISIONS, _norm, _utc_now, idempotency_key_for, open_journal_db,
    )


class StepInProgressError(TimeoutError):
    """Another owner holds a live lease for this step and waiting timed out."""


class StepOwnershipLostError(RuntimeError):
    """This call's lease was reclaimed before it could commit its result."""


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
        except sqlite3.Error as exc:
            logging.getLogger(__name__).warning("lease connection failed (%s)", type(exc).__name__)
            return
        warned = False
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
                except sqlite3.Error as exc:
                    # One warning per lease, without user input, SQL or file paths.
                    # Retry on the next beat. Commit still requires the same owner.
                    if not warned:
                        logging.getLogger(__name__).warning("lease renewal failed (%s)", type(exc).__name__)
                        warned = True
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
