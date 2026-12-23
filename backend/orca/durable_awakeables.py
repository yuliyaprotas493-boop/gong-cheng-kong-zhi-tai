"""Atomic approval suspension and resolution with an audit trail."""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

if __package__:
    from .durable_journal_db import VALID_DECISIONS, _norm, _utc_now
else:
    from durable_journal_db import VALID_DECISIONS, _norm, _utc_now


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
