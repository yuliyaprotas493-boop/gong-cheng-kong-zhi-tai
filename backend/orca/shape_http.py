#!/usr/bin/env python3
"""Authenticated HTTP adapter for shape_log.py mounted on sse_server /shape (Cutover 4).

NOTE: format=sse is a one-shot batch response then close, NOT a long-lived
push stream. Clients must reconnect/poll with Last-Event-ID to resume.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import shape_log  # noqa: E402

DEFAULT_SHAPE_DB = HERE / "shape-log.sqlite3"
_SHAPE_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_INT_RE = re.compile(r"^[0-9]{1,18}$")


def _resolve_db(db_path: str | Path | None = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    env_p = os.environ.get("SHAPE_LOG_DB", "").strip()
    return Path(env_p) if env_p else DEFAULT_SHAPE_DB


def handle_shape_request(
    query: str,
    headers: dict[str, str] | Any | None = None,
    *,
    db_path: str | Path | None = None,
) -> tuple[int, str, bytes]:
    """Parse `/shape?shape=X&offset=N&limit=M&format=json|sse` and return (status, ctype, body)."""
    qs = parse_qs(query or "")
    shape_key = (qs.get("shape") or ["tasks"])[0]
    if not _SHAPE_KEY_RE.fullmatch(shape_key):
        return 400, "application/json; charset=utf-8", json.dumps({"error": "invalid shape key"}).encode("utf-8")

    offset_raw = (qs.get("offset") or [None])[0]
    if offset_raw is None and headers is not None:
        offset_raw = headers.get("Last-Event-ID") or headers.get("last-event-id")
    if offset_raw is None:
        offset = 0
    elif _INT_RE.fullmatch(str(offset_raw).strip()):
        offset = int(str(offset_raw).strip())
    else:
        return 400, "application/json; charset=utf-8", json.dumps({"error": "offset must be non-negative int"}).encode("utf-8")

    limit_raw = (qs.get("limit") or ["200"])[0]
    if not _INT_RE.fullmatch(str(limit_raw).strip()):
        return 400, "application/json; charset=utf-8", json.dumps({"error": "limit must be positive int"}).encode("utf-8")
    if int(limit_raw) < 1:
        return 400, "application/json; charset=utf-8", json.dumps({"error": "limit must be positive int"}).encode("utf-8")
    limit = min(500, int(limit_raw))

    fmt = ((qs.get("format") or ["json"])[0]).lower()
    if fmt not in ("json", "sse"):
        return 400, "application/json; charset=utf-8", json.dumps({"error": "format must be json or sse"}).encode("utf-8")

    try:
        conn = shape_log.open_shape_db(_resolve_db(db_path))
        try:
            batch = shape_log.read_since(conn, shape_key=shape_key, offset=offset, limit=limit)
        finally:
            conn.close()
    except Exception as exc:  # DB missing/corrupt: explicit 500, never hang/no-response
        return 500, "application/json; charset=utf-8", json.dumps(
            {"error": "shape db unavailable", "detail": type(exc).__name__}).encode("utf-8")

    if fmt == "sse":
        wire = shape_log.format_sse_events(batch)
        return 200, "text/event-stream; charset=utf-8", wire.encode("utf-8")
    return 200, "application/json; charset=utf-8", json.dumps(batch, ensure_ascii=False).encode("utf-8")


def serve_shape_on_handler(handler: Any, parsed: Any) -> None:
    """Thin handler hook for backend/orca/sse_server.py::do_GET."""
    handler.close_connection = True  # one-shot batch, not long-lived push
    code, ctype, body = handle_shape_request(parsed.query, handler.headers)
    handler.send_response(code)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)
