"""Stage a cost ledger snapshot before validating and importing delta records."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

if __package__:
    from .genai_span_values import _validate_non_neg_int, _validate_text, _validate_timestamp
else:
    from genai_span_values import _validate_non_neg_int, _validate_text, _validate_timestamp

_DELTA_KINDS = ("delta", "session-delta", "usage-delta")
_TOKEN_FIELDS = (
    ("input", "input_tokens"),
    ("cacheRead", "cache_read_tokens"),
    ("cacheWrite", "cache_write_tokens"),
    ("output", "output_tokens"),
    ("reasoning", "reasoning_tokens"),
)


def _ledger_optional_text(row: dict, *keys: str) -> str:
    """First present non-None of keys must be a string; absent -> ''."""
    for key in keys:
        if key in row and row[key] is not None:
            return _validate_text(key, row[key])
    return ""


def _ledger_id_text(row: dict, *keys: str) -> str:
    """Identifier field: string, or int losslessly stringified; else invalid."""
    for key in keys:
        if key in row and row[key] is not None:
            val = row[key]
            if isinstance(val, bool) or not isinstance(val, (str, int)):
                raise ValueError(f"{key} must be a string or integer id, got {val!r}")
            return str(val).strip()
    return ""


def _parse_ledger_row(row: dict) -> dict[str, Any]:
    """Validate one delta row into record_span kwargs. Raises ValueError.

    Strict per-field: token/latency values must be non-negative ints (floats,
    numeric strings, bools, nulls and negatives are rejected, never coerced
    or clamped); a delta row must carry a tokens object and a seat; text
    fields present with the wrong type are rejected. Absent optional token
    sub-fields default to 0; absent model/provider/task stay empty.
    """
    seat_raw = None
    for key in ("seat", "person", "agent"):
        if key in row and row[key] is not None:
            seat_raw = _validate_text(key, row[key], allow_empty=False)
            break
    if seat_raw is None:
        raise ValueError("delta row has no seat/person/agent")

    if "tokens" not in row or not isinstance(row["tokens"], dict):
        raise ValueError(f"tokens must be an object, got {row.get('tokens')!r}")
    toks = row["tokens"]
    token_kwargs: dict[str, int] = {}
    for ledger_key, span_key in _TOKEN_FIELDS:
        if ledger_key in toks:
            token_kwargs[span_key] = _validate_non_neg_int(f"tokens.{ledger_key}", toks[ledger_key])
        else:
            token_kwargs[span_key] = 0

    latency = 0
    if "latencyMs" in row:
        latency = _validate_non_neg_int("latencyMs", row["latencyMs"])

    ts = None
    for key in ("ts", "at"):
        if key in row and row[key] is not None:
            ts = _validate_timestamp(key, row[key])
            break

    return {
        "seat": seat_raw.strip(),
        "model": _ledger_optional_text(row, "model"),
        "provider": _ledger_optional_text(row, "provider"),
        "task_id": _ledger_id_text(row, "taskId", "task_id"),
        "trace_hint": _ledger_id_text(row, "sessionId", "traceId"),
        "raw_id": _ledger_id_text(row, "id", "rowId"),
        "latency_ms": latency,
        "created_at_utc": ts,
        **token_kwargs,
    }


def _ledger_lines(source: Iterable[str]) -> Iterator[str]:
    # Text mode handles CRLF and CR. Keep splitlines semantics for the other
    # separators too: the line number and text are part of the fallback ID.
    for physical_line in source:
        yield from physical_line.splitlines()


def backfill_ledger(
    conn: sqlite3.Connection,
    path: Path,
    pm: dict[str, dict[str, float]],
    record_span: Callable[..., tuple[str, bool]],
) -> dict[str, int]:
    # Read errors must occur before any per-span commits. Keep small snapshots
    # in RAM and roll larger ones to an anonymous temporary file.
    from tempfile import SpooledTemporaryFile

    with SpooledTemporaryFile(max_size=1024 * 1024, mode="w+t", encoding="utf-8") as snapshot:
        with path.open(encoding="utf-8", errors="replace") as source:
            while chunk := source.read(64 * 1024):
                snapshot.write(chunk)
        snapshot.seek(0)
        return _import_rows(conn, _ledger_lines(snapshot), pm, record_span)


def _import_rows(
    conn: sqlite3.Connection,
    lines: Iterable[str],
    pm: dict[str, dict[str, float]],
    record_span: Callable[..., tuple[str, bool]],
) -> dict[str, int]:
    stats = {
        "imported": 0,
        "skipped_duplicate": 0,
        "skipped_non_delta": 0,
        "malformed": 0,
        "rejected": 0,
    }
    for idx, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            stats["malformed"] += 1
            continue
        if not isinstance(row, dict):
            stats["malformed"] += 1
            continue
        kind = row.get("kind")
        if kind not in _DELTA_KINDS:
            stats["skipped_non_delta"] += 1
            continue
        try:
            parsed = _parse_ledger_row(row)
        except ValueError:
            stats["rejected"] += 1
            continue
        raw_id = parsed.pop("raw_id")
        trace_hint = parsed.pop("trace_hint")
        if not raw_id:
            raw_id = hashlib.sha256(f"{idx}|{line}".encode("utf-8")).hexdigest()[:16]
        sid = f"ledger-{raw_id}"
        try:
            _, inserted = record_span(
                conn,
                span_id=sid,
                trace_id=trace_hint or sid,
                operation="ledger_backfill",
                outcome="ok",
                meta={"backfill_kind": kind},
                price_map=pm,
                **parsed,
            )
        except ValueError:
            # record_span re-validates everything; a ValueError here means the
            # row itself is invalid (database errors are sqlite3.Error and
            # propagate as systemic failures).
            stats["rejected"] += 1
            continue
        if inserted:
            stats["imported"] += 1
            continue
        # Duplicate id: identical re-import is a skip; conflicting content
        # under the same id is data corruption and must be counted, not hidden.
        existing = conn.execute(
            "SELECT seat, task_id, provider, model, input_tokens, cache_read_tokens,"
            " cache_write_tokens, output_tokens, reasoning_tokens, latency_ms"
            " FROM spans WHERE span_id = ?",
            (sid,),
        ).fetchone()
        expected = (
            parsed["seat"], parsed["task_id"], parsed["provider"], parsed["model"],
            parsed["input_tokens"], parsed["cache_read_tokens"],
            parsed["cache_write_tokens"], parsed["output_tokens"],
            parsed["reasoning_tokens"], parsed["latency_ms"],
        )
        if existing is not None and tuple(existing) == expected:
            stats["skipped_duplicate"] += 1
        else:
            stats["rejected"] += 1
    return stats
