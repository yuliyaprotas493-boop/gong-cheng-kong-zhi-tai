#!/usr/bin/env python3
"""Shape-Log incremental SSE sync in SQLite (Wave 3 / Step 6).

Boundary contract (what clients and the serving layer must know):

- ``seq`` is a *database-global* monotonic sequence, not per-shape.
  Reading one ``shape_key`` therefore legitimately sees gaps where other
  shapes' rows sit (e.g. tasks seqs 1, 3, 7). A gap is not data loss;
  clients must advance their offset to ``next_offset`` / the last
  ``id:`` they processed, never expect ``offset + 1``.
- ``offset`` is that global seq: ``read_since`` returns rows with
  ``seq > offset``. On SSE reconnect the client sends its last processed
  seq as ``Last-Event-ID``; parse it with :func:`parse_last_event_id`
  and pass it as ``offset``. An empty batch is normal: ``changes == []``,
  ``next_offset == offset``, ``up_to_date == True``, and the SSE wire
  form is a single ``up-to-date`` control frame.
- Identifiers are normalized once at the boundary (stripped) and the
  normalized form is stored and queried, so ``" tasks "`` == ``"tasks"``
  on both append and read.
- ``format_sse_events`` only formats frames. Heartbeats, proxy timeouts,
  retry/backoff, backpressure, and persisting the client offset after
  processing are the serving layer's job; this module alone does not
  provide end-to-end zero-loss delivery.
- No retention/compaction yet: the log grows unbounded and an offset
  older than a future retention window cannot currently be detected.
  Before enabling cleanup, add an explicit "offset too old, resync from
  snapshot" signal; until then do not delete rows clients may resume
  from.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_OPS = frozenset({"insert", "update", "delete"})

_SHAPE_LOG_DDL = """
CREATE TABLE {name} (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    shape_key TEXT NOT NULL CHECK (length(trim(shape_key)) > 0),
    op TEXT NOT NULL CHECK (op IN ('insert', 'update', 'delete')),
    entity_id TEXT NOT NULL CHECK (length(trim(entity_id)) > 0),
    payload_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
)
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _norm(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string, got {type(value).__name__}")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def open_shape_db(db_path: str | Path) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=10000;")
    _ensure_schema(conn)
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """Create current schema, migrating a pre-CHECK table preserving seq."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'shape_log'"
        ).fetchone()
        if row is None:
            conn.execute(_SHAPE_LOG_DDL.format(name="shape_log"))
        elif "CHECK" not in str(row[0]).upper():
            conn.execute(_SHAPE_LOG_DDL.format(name="shape_log_new"))
            conn.execute(
                """
                INSERT INTO shape_log_new (seq, shape_key, op, entity_id, payload_json, created_at_utc)
                SELECT seq, trim(shape_key), op, trim(entity_id), payload_json, created_at_utc
                FROM shape_log
                """
            )
            conn.execute("DROP TABLE shape_log")
            conn.execute("ALTER TABLE shape_log_new RENAME TO shape_log")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_shape_key_seq ON shape_log (shape_key, seq)"
        )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def append_change(
    conn: sqlite3.Connection,
    *,
    shape_key: str,
    op: str,
    entity_id: str,
    payload: dict[str, Any],
) -> int:
    """Append one change; returns its global seq. Safe across connections."""
    shape_key = _norm(shape_key, "shape_key")
    entity_id = _norm(entity_id, "entity_id")
    op = _norm(op, "op").lower()
    if op not in VALID_OPS:
        raise ValueError(f"op must be one of {sorted(VALID_OPS)}, got {op!r}")
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    ts = _utc_now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "INSERT INTO shape_log (shape_key, op, entity_id, payload_json, created_at_utc) VALUES (?, ?, ?, ?, ?)",
            (shape_key, op, entity_id, data, ts),
        )
        seq = int(cur.lastrowid)
        conn.execute("COMMIT")
        return seq
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def parse_last_event_id(value: str | int | None) -> int:
    """Parse an SSE ``Last-Event-ID`` header into a read offset.

    Missing/empty means "from the beginning" (0). Anything that is not a
    non-negative integer raises ``ValueError`` so the serving layer can
    reject the request instead of silently resyncing from a wrong place.
    """
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError(f"invalid Last-Event-ID: {value!r}")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"invalid Last-Event-ID: {value!r}")
        return value
    text = str(value).strip()
    if not text:
        return 0
    if not text.isdigit():
        raise ValueError(f"invalid Last-Event-ID: {value!r}")
    return int(text)


def read_since(
    conn: sqlite3.Connection,
    *,
    shape_key: str,
    offset: int = 0,
    limit: int = 200,
) -> dict[str, Any]:
    """Return deltas with global ``seq > offset`` for one shape.

    Seqs may gap (other shapes interleave); ``next_offset`` is the last
    returned seq, or ``offset`` unchanged for an empty batch.
    """
    shape_key = _norm(shape_key, "shape_key")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be an int >= 0")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be an int >= 1")
    rows = conn.execute(
        """
        SELECT seq, shape_key, op, entity_id, payload_json, created_at_utc
        FROM shape_log
        WHERE shape_key = ? AND seq > ?
        ORDER BY seq ASC
        LIMIT ?
        """,
        (shape_key, offset, limit + 1),
    ).fetchall()
    has_more = len(rows) > limit
    page = rows[:limit]
    changes = [
        {
            "seq": int(r["seq"]),
            "shape_key": r["shape_key"],
            "op": r["op"],
            "entity_id": r["entity_id"],
            "payload": json.loads(r["payload_json"]),
            "created_at_utc": r["created_at_utc"],
        }
        for r in page
    ]
    next_offset = changes[-1]["seq"] if changes else offset
    return {
        "shape_key": shape_key,
        "offset": offset,
        "next_offset": next_offset,
        "up_to_date": not has_more,
        "changes": changes,
    }


def format_sse_events(batch: dict[str, Any]) -> str:
    """Format a `read_since` batch into standard SSE wire frames.

    Each ``data:`` line is single-line JSON (newlines/control characters
    in payloads are escaped by the JSON encoder). An up-to-date batch
    ends with an ``up-to-date`` control frame whose ``id:`` is
    ``next_offset``, so a client that only saw the control frame still
    resumes from the right offset.
    """
    if not isinstance(batch, dict) or "changes" not in batch or "next_offset" not in batch:
        raise ValueError("batch must be a read_since result")
    frames: list[str] = []
    for ch in batch["changes"]:
        frames.append(
            f"id: {ch['seq']}\n"
            f"event: change\n"
            f"data: {json.dumps(ch, ensure_ascii=False, separators=(',', ':'))}\n\n"
        )
    if batch.get("up_to_date"):
        ctrl = {"shape_key": batch["shape_key"], "offset": batch["next_offset"], "control": "up-to-date"}
        frames.append(
            f"id: {batch['next_offset']}\n"
            f"event: up-to-date\n"
            f"data: {json.dumps(ctrl, ensure_ascii=False, separators=(',', ':'))}\n\n"
        )
    return "".join(frames)
