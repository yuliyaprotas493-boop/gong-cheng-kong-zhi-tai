#!/usr/bin/env python3
"""Bi-temporal failure/lesson lineage in SQLite (Graphiti-distilled, Wave 3 / Step 5).

Zero Neo4j / zero external dependencies:
- Every rejection or postmortem lesson carries two independent time axes:
  1) valid_from_utc / valid_to_utc (when the rule holds in the codebase)
  2) recorded_at_utc / superseded_at_utc (immutable audit ingestion time)
- Superseding a lesson closes the old row atomically under BEGIN IMMEDIATE without deletion.

Fail-closed time/lineage contract (step5 rework,异家族复审必修):
- All timestamps must be ISO-8601 with an explicit timezone (Z or ±HH:MM);
  naive or malformed values are rejected. Accepted values are normalized to
  canonical UTC `YYYY-MM-DDTHH:MM:SS.mmmZ` before storage/comparison, so the
  lexicographic string comparisons in queries are true time comparisons.
  Sub-millisecond precision is rejected rather than truncated.
- Supersession rejects: unknown target, already-superseded target (duplicate
  branch), self-supersession, cross-seat / cross-category lineage, a new
  valid_from at or before the old lesson's valid_from (inverted/empty valid
  interval), and a recorded_at at or before the old lesson's recorded_at
  (inverted audit interval). A rejected supersession changes nothing.
"""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# CHECK constraints and the unique supersedes index are defense-in-depth for
# newly created databases; pre-existing databases are not auto-migrated, so the
# Python-layer validation in record_lesson remains the primary gate.
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS bitemporal_lessons (
    lesson_id TEXT PRIMARY KEY,
    seat TEXT NOT NULL CHECK (length(trim(seat)) > 0),
    category TEXT NOT NULL CHECK (length(trim(category)) > 0),
    symptom TEXT NOT NULL,
    fix_rule TEXT NOT NULL CHECK (length(trim(fix_rule)) > 0),
    evidence_ref TEXT NOT NULL DEFAULT '',
    supersedes_lesson_id TEXT,
    valid_from_utc TEXT NOT NULL,
    valid_to_utc TEXT CHECK (valid_to_utc IS NULL OR valid_to_utc > valid_from_utc),
    recorded_at_utc TEXT NOT NULL,
    superseded_at_utc TEXT CHECK (superseded_at_utc IS NULL OR superseded_at_utc > recorded_at_utc)
);
CREATE INDEX IF NOT EXISTS idx_bt_seat_valid ON bitemporal_lessons (seat, valid_from_utc, valid_to_utc);
CREATE INDEX IF NOT EXISTS idx_bt_cat ON bitemporal_lessons (category);
CREATE UNIQUE INDEX IF NOT EXISTS idx_bt_supersedes_unique
    ON bitemporal_lessons (supersedes_lesson_id)
    WHERE supersedes_lesson_id IS NOT NULL;
"""

# YYYY-MM-DDTHH:MM:SS[.fff](Z|±HH:MM) — explicit timezone required, at most
# millisecond precision so the canonical form stays fixed-width.
_TS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})$"
)


def normalize_utc(value: Any, field_name: str) -> str:
    """Validate an ISO-8601 timestamp and return canonical UTC `...SS.mmmZ`.

    Rejects non-strings, naive timestamps (no timezone), date-only or
    space-separated forms, sub-millisecond precision, and impossible dates.
    Offsets are converted to UTC. The canonical fixed-width form makes string
    ordering identical to time ordering.
    """
    if not isinstance(value, str) or not _TS_RE.match(value):
        raise ValueError(
            f"{field_name} must be ISO-8601 with explicit timezone "
            f"(e.g. 2026-12-01T00:00:00Z or 2026-12-01T08:00:00+08:00), got {value!r}"
        )
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    # fromisoformat rejects impossible dates/times (month 13, hour 25, leap
    # second :60) with ValueError; let it propagate with field context.
    utc = parsed.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def _normalize_utc_field(value: Any, field_name: str) -> str:
    try:
        return normalize_utc(value, field_name)
    except ValueError as exc:
        # Re-raise with the field name guaranteed present (fromisoformat errors
        # do not carry it).
        if field_name in str(exc):
            raise
        raise ValueError(f"{field_name} is not a valid timestamp: {value!r} ({exc})") from exc


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def open_lessons_db(db_path: str | Path) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.executescript(SCHEMA_SQL)
    return conn


def _require_str(value: Any, field_name: str, *, non_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string, got {value!r}")
    if non_empty and not value.strip():
        raise ValueError(f"{field_name} must be non-empty")
    return value


def record_lesson(
    conn: sqlite3.Connection,
    *,
    seat: str,
    category: str,
    symptom: str,
    fix_rule: str,
    evidence_ref: str = "",
    supersedes_lesson_id: str | None = None,
    valid_from_utc: str | None = None,
    recorded_at_utc: str | None = None,
    lesson_id: str | None = None,
) -> str:
    _require_str(seat, "seat", non_empty=True)
    _require_str(category, "category", non_empty=True)
    _require_str(symptom, "symptom")
    _require_str(fix_rule, "fix_rule", non_empty=True)
    _require_str(evidence_ref, "evidence_ref")
    if supersedes_lesson_id is not None:
        _require_str(supersedes_lesson_id, "supersedes_lesson_id", non_empty=True)
    if lesson_id is not None:
        _require_str(lesson_id, "lesson_id", non_empty=True)

    recorded_defaulted = recorded_at_utc is None
    valid_defaulted = valid_from_utc is None
    now = _normalize_utc_field(recorded_at_utc, "recorded_at_utc") \
        if recorded_at_utc is not None else utc_now_iso()
    vfrom = _normalize_utc_field(valid_from_utc, "valid_from_utc") \
        if valid_from_utc is not None else now
    lid = lesson_id or f"les-{uuid.uuid4().hex[:12]}"
    seat_clean = seat.strip()
    category_clean = category.strip()

    if supersedes_lesson_id is not None and supersedes_lesson_id == lid:
        raise ValueError(f"lesson cannot supersede itself: {lid}")

    conn.execute("BEGIN IMMEDIATE")
    try:
        if supersedes_lesson_id:
            old = conn.execute(
                "SELECT lesson_id, seat, category, valid_from_utc, valid_to_utc, "
                "recorded_at_utc, superseded_at_utc "
                "FROM bitemporal_lessons WHERE lesson_id = ?",
                (supersedes_lesson_id,),
            ).fetchone()
            if old is None:
                raise KeyError(f"supersedes_lesson_id not found: {supersedes_lesson_id}")
            if old["valid_to_utc"] is not None or old["superseded_at_utc"] is not None:
                raise ValueError(
                    f"lesson {supersedes_lesson_id} is already superseded; "
                    "duplicate supersession branch rejected"
                )
            child = conn.execute(
                "SELECT lesson_id FROM bitemporal_lessons WHERE supersedes_lesson_id = ?",
                (supersedes_lesson_id,),
            ).fetchone()
            if child is not None:
                raise ValueError(
                    f"lesson {supersedes_lesson_id} already has successor "
                    f"{child['lesson_id']}; duplicate supersession branch rejected"
                )
            if old["seat"] != seat_clean or old["category"] != category_clean:
                raise ValueError(
                    "supersession lineage must stay within the same seat and category: "
                    f"old=({old['seat']}, {old['category']}) new=({seat_clean}, {category_clean})"
                )
            # Stored timestamps are canonical UTC, so string compare is time compare.
            if now <= old["recorded_at_utc"]:
                # Rapid-fire supersession with defaulted timestamps can land in
                # the same millisecond as the old record; bump the defaulted
                # clock by 1ms to keep the audit axis strictly monotonic.
                # Explicit recorded_at_utc stays strict, and a far-future old
                # recorded_at is never papered over.
                old_recorded = datetime.fromisoformat(
                    old["recorded_at_utc"].replace("Z", "+00:00"))
                now_dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
                if recorded_defaulted and old_recorded - now_dt < timedelta(seconds=1):
                    bumped = old_recorded + timedelta(milliseconds=1)
                    now = bumped.strftime("%Y-%m-%dT%H:%M:%S.") + \
                        f"{bumped.microsecond // 1000:03d}Z"
                    if valid_defaulted:
                        vfrom = now
                else:
                    raise ValueError(
                        f"recorded_at_utc {now} must be after superseded lesson's "
                        f"recorded_at_utc {old['recorded_at_utc']} (inverted audit interval)"
                    )
            if vfrom <= old["valid_from_utc"]:
                raise ValueError(
                    f"valid_from_utc {vfrom} must be after superseded lesson's "
                    f"valid_from_utc {old['valid_from_utc']} (inverted/empty valid interval)"
                )
            cur = conn.execute(
                """
                UPDATE bitemporal_lessons
                SET valid_to_utc = ?, superseded_at_utc = ?
                WHERE lesson_id = ? AND valid_to_utc IS NULL AND superseded_at_utc IS NULL
                """,
                (vfrom, now, supersedes_lesson_id),
            )
            if cur.rowcount != 1:
                raise ValueError(
                    f"lesson {supersedes_lesson_id} changed concurrently; supersession aborted"
                )
        try:
            conn.execute(
                """
                INSERT INTO bitemporal_lessons (
                    lesson_id, seat, category, symptom, fix_rule, evidence_ref,
                    supersedes_lesson_id, valid_from_utc, valid_to_utc, recorded_at_utc, superseded_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL)
                """,
                (lid, seat_clean, category_clean, symptom.strip(), fix_rule.strip(),
                 evidence_ref, supersedes_lesson_id, vfrom, now),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"lesson insert rejected (duplicate lesson_id {lid!r}?): {exc}") from exc
        conn.execute("COMMIT")
        return lid
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def query_lessons(
    conn: sqlite3.Connection,
    *,
    seat: str | None = None,
    category: str | None = None,
    as_of_valid_utc: str | None = None,
    as_of_recorded_utc: str | None = None,
) -> list[dict[str, Any]]:
    """Query lessons active at (as_of_valid_utc, as_of_recorded_utc) — defaults to now.

    Bounds accept any explicit-timezone ISO-8601 form and are normalized to
    canonical UTC before comparison; naive/malformed bounds raise ValueError.
    """
    v_at = _normalize_utc_field(as_of_valid_utc, "as_of_valid_utc") \
        if as_of_valid_utc is not None else utc_now_iso()
    r_at = _normalize_utc_field(as_of_recorded_utc, "as_of_recorded_utc") \
        if as_of_recorded_utc is not None else utc_now_iso()
    if seat is not None:
        _require_str(seat, "seat")
    if category is not None:
        _require_str(category, "category")
    clauses = [
        "valid_from_utc <= ?",
        "(valid_to_utc IS NULL OR valid_to_utc > ?)",
        "recorded_at_utc <= ?",
        "(superseded_at_utc IS NULL OR superseded_at_utc > ?)",
    ]
    params: list[Any] = [v_at, v_at, r_at, r_at]
    if seat:
        clauses.append("seat = ?")
        params.append(seat)
    if category:
        clauses.append("category = ?")
        params.append(category)
    sql = f"SELECT * FROM bitemporal_lessons WHERE {' AND '.join(clauses)} ORDER BY valid_from_utc ASC, lesson_id ASC"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]
