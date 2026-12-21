#!/usr/bin/env python3
"""Prefix Cache hygiene & session-level model pinning (Wave 1 / Step 2).

Prevents the two real-world prompt-cache killers:
1. Dynamic tokens (timestamps, UUIDs, volatile IDs) injected into static prefix blocks.
2. Mid-session model switching (RouteLLM/Bifrost lesson: pin model per session_id).

HEURISTIC LIMIT (rework 2026-12-21, review step2-复审2): ``lint_static_prefix``
and ``strict=True`` are best-effort pattern matching, NOT a proof that a prefix
is static. Rules cover common timestamp shapes (any year, ISO/slash/RFC-2822,
labelled epochs), UUID/ULID/long-hex/random IDs, and volatile key names across
case and separator variants (``request_id`` / ``requestId`` / ``Request-ID``),
but a novel dynamic format can still slip through. Callers must not treat a
clean lint as a cache-stability guarantee; keep dynamic values in the tail by
construction and use lint only as a safety net. ``assemble_prompt_blocks``
reports this via ``lint_is_heuristic: True``.

Pin-store schema contract: a legacy pin table missing only the ``seat``
column is migrated in place (``seat`` added with default ``''`` = unknown;
existing rows keep their model/prefix pin, and reusing such a session under
any seat raises :class:`SeatMismatchError` until an explicit
``allow_override=True`` migration assigns the seat -- the unknown seat is
never silently claimed by the first caller). Any other schema
incompatibility (other required columns missing, an extra NOT NULL column
without a default, a non-table object with the pin table's name, ...) or an
unreadable/corrupt file raises :class:`PinStoreCorruptedError`; a raw
``sqlite3.OperationalError`` never leaks for a schema problem. Transient
lock contention (SQLITE_BUSY/LOCKED) is *not* corruption and propagates as
the original sqlite error so callers can retry.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal


class PrefixCacheViolationError(ValueError):
    """Raised in strict mode when dynamic volatile tokens pollute the frozen prefix."""


class ModelDriftError(ValueError):
    """Raised when a session attempts to switch models mid-session without override."""


class SeatMismatchError(ModelDriftError):
    """Raised when an existing session pin is reused under a different seat.

    A session_id is unique only within its seat; silently reusing another
    seat's pin would cross-wire model/prefix state. Use allow_override=True
    for an explicit, recorded migration.
    """


class PrefixChangedError(ModelDriftError):
    """Raised under prefix_change_policy='reject' when the frozen prefix changed."""


class PinStoreCorruptedError(RuntimeError):
    """Raised when the pin DB is unreadable/corrupt.

    Unlike the symbol cache, pins are NOT disposable: silently recreating the
    store would drop every session's model pin and re-enable drift, so this
    fails loudly for an operator instead of auto-recovering.
    """


# Volatile key names, separator/case-insensitive: request_id, requestId,
# Request-ID, REQUEST ID all match. Bare now/today/date/time keys are NOT
# flagged (too common as ordinary code identifiers in raw repo maps); a
# timestamp value after them is still caught by the timestamp rules.
_VOLATILE_KEY = (
    r"(?:current[-_ ]?time|current[-_ ]?date|now[-_ ]?iso|timestamp|epoch|"
    r"request[-_ ]?id|trace[-_ ]?id|span[-_ ]?id|session[-_ ]?id|"
    r"correlation[-_ ]?id|message[-_ ]?id|run[-_ ]?id|job[-_ ]?id|"
    r"nonce|random[-_ ]?id)"
)
# camelCase forms have no separator: requestId, traceId, sessionId, currentTime
_VOLATILE_KEY_CAMEL = (
    r"(?:currentTime|currentDate|nowIso|requestId|traceId|spanId|sessionId|"
    r"correlationId|messageId|runId|jobId|randomId)"
)

DYNAMIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # ISO-like datetime, ANY year (1999/2035 included), T or space, optional
    # fractional seconds / timezone. Also date-only with a time-ish context is
    # covered by the labelled-key rule below.
    ("iso_timestamp", re.compile(
        r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\b")),
    # Slash / dotted dates with time: 2026/12/21 14:00, 21.12.2026 14:00:05
    ("slash_timestamp", re.compile(
        r"\b(?:\d{4}/\d{1,2}/\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}\.\d{1,2}\.\d{4})"
        r"[ ,]+(?:at\s+)?\d{1,2}:\d{2}(?::\d{2})?\b")),
    # RFC-2822 / HTTP date: Mon, 21 Dec 2026 14:00:00 GMT
    ("rfc2822_timestamp", re.compile(
        r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),\s+\d{1,2}\s+"
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{4}\s+\d{2}:\d{2}:\d{2}\b")),
    # Bare epoch seconds/millis in the plausible modern range (2001..2286 s).
    ("unix_epoch_10_13", re.compile(r"\b1\d{9}(?:\d{3})?\b")),
    # Labelled epoch of any plausible length, incl. older/shorter values.
    ("labelled_epoch", re.compile(
        r"\b(?:epoch|timestamp|unix[-_ ]?time|ts)\s*[:=]\s*['\"]?\d{9,13}\b", re.I)),
    # UUID any version/variant, case-insensitive.
    ("uuid", re.compile(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)),
    # ULID (26-char Crockford base32, time-ordered random ID).
    ("ulid", re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")),
    # Long hex blobs (git SHA / hash / token): stable-looking but busts cache
    # on every change; labelled 32-hex (md5/uuid-no-dashes) included.
    ("long_hex_id", re.compile(r"\b[0-9a-f]{40,64}\b", re.I)),
    ("labelled_hex_id", re.compile(
        r"\b\w*(?:id|token|hash|nonce|key)\s*[:=]\s*['\"]?[0-9a-f]{32}\b", re.I)),
    # Labelled random-looking ID/token value (nanoid/base64url-ish, >=16 chars
    # mixing cases or digits). A long random value in a static prefix is a
    # cache buster (and possibly a leaked secret) either way.
    ("labelled_random_id", re.compile(
        r"\b\w*(?:id|token|nonce)\s*[:=]\s*['\"]?(?=[A-Za-z0-9_-]*\d)"
        r"(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{16,}\b", re.I)),
    # Volatile key names across case/separator variants, with a value.
    ("volatile_key", re.compile(rf"\b{_VOLATILE_KEY}\s*[:=]", re.I)),
    ("volatile_key_camel", re.compile(rf"\b{_VOLATILE_KEY_CAMEL}\s*[:=]")),
    # Prose forms: "current time is ...", "today is ...", "now is ..."
    ("volatile_prose", re.compile(
        r"\b(?:current\s+(?:time|date)|today|now)\s+is\b", re.I)),
)

PIN_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS session_model_pins (
    session_id TEXT PRIMARY KEY,
    seat TEXT NOT NULL,
    model TEXT NOT NULL,
    prefix_sha256 TEXT NOT NULL,
    pinned_at_utc TEXT NOT NULL
);
"""
_PIN_REQUIRED_COLUMNS = frozenset(
    {"session_id", "seat", "model", "prefix_sha256", "pinned_at_utc"}
)
# Legacy tables predating seat pinning lack exactly this column; it is the
# only column that can be added without inventing pin data ('' = unknown).
_PIN_MIGRATABLE_MISSING = frozenset({"seat"})


def lint_static_prefix(text: str) -> list[dict[str, str]]:
    """Return dynamic patterns found in a supposed-static prefix.

    HEURISTIC: an empty result means "no known pattern matched", not "this
    prefix is guaranteed static". See module docstring.
    """
    findings: list[dict[str, str]] = []
    for name, pat in DYNAMIC_PATTERNS:
        m = pat.search(text)
        if m:
            findings.append({"rule": name, "match": m.group(0)})
    return findings


def assemble_prompt_blocks(
    *,
    tools_spec: str,
    system_prompt: str,
    static_repo_map: str,
    dynamic_task_tail: str,
    strict: bool = True,
) -> dict[str, Any]:
    """Assemble blocks in canonical Prefix-Cache order: tools -> system -> repo_map -> dynamic.

    ``strict=True`` raises on lint findings, but lint is heuristic (see module
    docstring): strict mode reduces, and cannot eliminate, cache-busting
    dynamic content. The result carries ``lint_is_heuristic: True`` so callers
    cannot mistake a clean pass for a guarantee.
    """
    frozen_prefix = "\n\n".join(
        part.strip() for part in (tools_spec, system_prompt, static_repo_map) if part and part.strip()
    )
    violations = lint_static_prefix(frozen_prefix)
    if strict and violations:
        summary = ", ".join(f"{v['rule']}({v['match']})" for v in violations)
        raise PrefixCacheViolationError(f"Dynamic token(s) in frozen prefix would bust prompt cache: {summary}")

    prefix_sha = hashlib.sha256(frozen_prefix.encode("utf-8")).hexdigest()
    return {
        "frozen_prefix": frozen_prefix,
        "prefix_sha256": prefix_sha,
        "dynamic_tail": dynamic_task_tail.strip(),
        "violations": violations,
        "lint_is_heuristic": True,
        "messages": [
            {"role": "system", "content": frozen_prefix, "cache_control": {"type": "ephemeral"}},
            {"role": "user", "content": dynamic_task_tail.strip()},
        ],
    }


def _is_lock_error(exc: sqlite3.DatabaseError) -> bool:
    """SQLITE_BUSY (5) / SQLITE_LOCKED (6): transient, not corruption."""
    return getattr(exc, "sqlite_errorcode", None) in (5, 6)


def _pin_corrupted(p: Path, detail: str) -> PinStoreCorruptedError:
    return PinStoreCorruptedError(
        f"pin store at {p} is unreadable, corrupt, or schema-incompatible "
        f"({detail}); refusing to silently discard existing session pins -- "
        "restore, migrate, or remove it explicitly"
    )


def _ensure_pin_schema(conn: sqlite3.Connection, p: Path) -> None:
    """Create the pin table, migrate a legacy seat-less table, or fail loudly.

    Runs inside the caller's BEGIN IMMEDIATE so two openers cannot race the
    ALTER. ``CREATE TABLE IF NOT EXISTS`` alone would leave a legacy table
    untouched and let a later query leak ``sqlite3.OperationalError``; the
    explicit column check is what closes that hole.
    """
    obj = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = 'session_model_pins'"
    ).fetchone()
    if obj is None:
        conn.execute(PIN_SCHEMA_SQL)
        return
    if obj[0] != "table":
        raise _pin_corrupted(p, f"session_model_pins is a {obj[0]}, not a table")
    # table_info rows: (cid, name, type, notnull, dflt_value, pk)
    cols = conn.execute("PRAGMA table_info(session_model_pins)").fetchall()
    by_name = {str(c[1]).lower(): c for c in cols}
    missing = _PIN_REQUIRED_COLUMNS - by_name.keys()
    if missing:
        if missing == _PIN_MIGRATABLE_MISSING:
            conn.execute(
                "ALTER TABLE session_model_pins "
                "ADD COLUMN seat TEXT NOT NULL DEFAULT ''"
            )
        else:
            raise _pin_corrupted(
                p,
                "session_model_pins is missing required column(s): "
                + ", ".join(sorted(missing)),
            )
    for name, col in by_name.items():
        if name in _PIN_REQUIRED_COLUMNS:
            continue
        notnull, dflt_value, pk = col[3], col[4], col[5]
        if pk or (notnull and dflt_value is None):
            # An INSERT naming only the required columns could never
            # satisfy this column; that is an incompatible schema, and it
            # must surface here, not as a leaked IntegrityError mid-pin.
            raise _pin_corrupted(
                p, f"session_model_pins has incompatible extra column {name!r}"
            )


def _open_pin_db(db_path: str | Path) -> sqlite3.Connection:
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        # Probe: a non-SQLite/corrupt file raises DatabaseError here.
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        conn.execute("BEGIN IMMEDIATE")
        try:
            _ensure_pin_schema(conn, p)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return conn
    except PinStoreCorruptedError:
        if conn is not None:
            conn.close()
        raise
    except sqlite3.DatabaseError as exc:
        if conn is not None:
            conn.close()
        if _is_lock_error(exc):
            raise
        raise _pin_corrupted(p, str(exc)) from exc


def pin_session_model(
    db_path: str | Path,
    *,
    session_id: str,
    seat: str,
    model: str,
    prefix_sha256: str,
    allow_override: bool = False,
    prefix_change_policy: Literal["report", "reject", "rebuild"] = "report",
) -> dict[str, Any]:
    """Pin (session_id -> seat, model, prefix_sha256) under BEGIN IMMEDIATE.

    Identity rules (rework 2026-12-21):
    - Same session_id under a DIFFERENT seat raises SeatMismatchError, even
      with the same model. ``allow_override=True`` is the explicit migration
      path and updates seat+model+prefix together (status ``overridden``).
    - Model switch without override raises ModelDriftError (unchanged).
    - Prefix change with same seat+model follows ``prefix_change_policy``:
      ``report`` (default, backwards-compatible: status
      ``pinned_prefix_changed``, pin untouched, caller decides), ``reject``
      (raise PrefixChangedError -- use when the prefix must stay frozen), or
      ``rebuild`` (update the pinned prefix, status ``prefix_rebuilt`` -- the
      caller accepts a cold cache for this session). ``allow_override=True``
      also updates the prefix regardless of policy.
    - A legacy seat-less table is migrated on open (see module docstring);
      its pre-existing sessions have unknown seat ``''`` and therefore raise
      SeatMismatchError until ``allow_override=True`` assigns a seat.
      Schema-incompatible/corrupt stores raise PinStoreCorruptedError,
      never a raw sqlite3.OperationalError.
    """
    if not session_id.strip() or not seat.strip() or not model.strip() or not prefix_sha256.strip():
        raise ValueError("session_id, seat, model and prefix_sha256 must be non-empty")
    if prefix_change_policy not in ("report", "reject", "rebuild"):
        raise ValueError(f"unknown prefix_change_policy: {prefix_change_policy!r}")
    conn = _open_pin_db(db_path)
    try:
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT * FROM session_model_pins WHERE session_id = ? LIMIT 2",
                (session_id,),
            ).fetchall()
            if len(rows) > 1:
                raise _pin_corrupted(
                    Path(db_path), f"duplicate pin rows for session {session_id!r}"
                )
            row = rows[0] if rows else None
            if row is not None and not all(
                isinstance(row[col], str) and row[col]
                for col in ("model", "prefix_sha256")
            ):
                raise _pin_corrupted(
                    Path(db_path),
                    f"pin row for session {session_id!r} has empty/non-text "
                    "model or prefix_sha256",
                )
            ts = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            if row is not None:
                if row["seat"] != seat and not allow_override:
                    raise SeatMismatchError(
                        f"Session {session_id!r} is pinned under seat {row['seat']!r}; "
                        f"refusing reuse under seat {seat!r} (allow_override=True migrates explicitly)"
                    )
                if row["model"] != model and not allow_override:
                    raise ModelDriftError(
                        f"Session {session_id!r} pinned to {row['model']!r}; refusing mid-session switch to {model!r}"
                    )
                prefix_changed = row["prefix_sha256"] != prefix_sha256
                if allow_override and (row["seat"] != seat or row["model"] != model or prefix_changed):
                    conn.execute(
                        "UPDATE session_model_pins SET seat = ?, model = ?, prefix_sha256 = ?, "
                        "pinned_at_utc = ? WHERE session_id = ?",
                        (seat, model, prefix_sha256, ts, session_id),
                    )
                    conn.execute("COMMIT")
                    return {"session_id": session_id, "seat": seat, "model": model,
                            "prefix_sha256": prefix_sha256, "status": "overridden"}
                if prefix_changed and prefix_change_policy == "reject":
                    raise PrefixChangedError(
                        f"Session {session_id!r} prefix changed "
                        f"({row['prefix_sha256'][:12]}... -> {prefix_sha256[:12]}...); "
                        "policy=reject keeps the frozen prefix -- start a new session or rebuild explicitly"
                    )
                if prefix_changed and prefix_change_policy == "rebuild":
                    conn.execute(
                        "UPDATE session_model_pins SET prefix_sha256 = ?, pinned_at_utc = ? "
                        "WHERE session_id = ?",
                        (prefix_sha256, ts, session_id),
                    )
                    conn.execute("COMMIT")
                    return {"session_id": session_id, "seat": seat, "model": model,
                            "prefix_sha256": prefix_sha256, "status": "prefix_rebuilt"}
                conn.execute("COMMIT")
                return {
                    "session_id": session_id,
                    "seat": row["seat"],
                    "model": row["model"],
                    "prefix_sha256": row["prefix_sha256"],
                    "status": "pinned_prefix_changed" if prefix_changed else "pinned_warm",
                }

            conn.execute(
                "INSERT INTO session_model_pins (session_id, seat, model, prefix_sha256, pinned_at_utc) VALUES (?, ?, ?, ?, ?)",
                (session_id, seat, model, prefix_sha256, ts),
            )
            conn.execute("COMMIT")
            return {"session_id": session_id, "seat": seat, "model": model,
                    "prefix_sha256": prefix_sha256, "status": "created"}
        except sqlite3.DatabaseError as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            if _is_lock_error(exc):
                raise
            raise _pin_corrupted(Path(db_path), str(exc)) from exc
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
