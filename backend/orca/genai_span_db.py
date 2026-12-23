"""SQLite schema and connections for local GenAI spans."""
from __future__ import annotations

import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DB_PATH = HERE / "genai-spans.sqlite3"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS spans (
    span_id TEXT PRIMARY KEY CHECK (length(trim(span_id)) > 0),
    trace_id TEXT NOT NULL CHECK (length(trim(trace_id)) > 0),
    parent_span_id TEXT,
    task_id TEXT NOT NULL DEFAULT '',
    seat TEXT NOT NULL CHECK (length(trim(seat)) > 0),
    operation TEXT NOT NULL DEFAULT 'chat',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    cache_read_tokens INTEGER NOT NULL DEFAULT 0 CHECK (cache_read_tokens >= 0),
    cache_write_tokens INTEGER NOT NULL DEFAULT 0 CHECK (cache_write_tokens >= 0),
    output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    reasoning_tokens INTEGER NOT NULL DEFAULT 0 CHECK (reasoning_tokens >= 0),
    estimated_cost_usd REAL CHECK (estimated_cost_usd IS NULL OR estimated_cost_usd >= 0),
    actual_cost_usd REAL CHECK (actual_cost_usd IS NULL OR actual_cost_usd >= 0),
    cost_source TEXT NOT NULL DEFAULT 'unpriced'
        CHECK (cost_source IN ('price_map_estimate', 'actual_billed', 'unpriced')),
    latency_ms INTEGER NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    outcome TEXT NOT NULL DEFAULT 'ok'
        CHECK (outcome IN ('ok', 'error', 'rejected', 'timeout')),
    rework_of_span_id TEXT,
    error_code TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_spans_created ON spans (created_at_utc);
CREATE INDEX IF NOT EXISTS idx_spans_seat_created ON spans (seat, created_at_utc);
CREATE INDEX IF NOT EXISTS idx_spans_task ON spans (task_id);
CREATE INDEX IF NOT EXISTS idx_spans_model ON spans (model);
"""


def open_db(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open SQLite in WAL mode with manual transaction control (isolation_level=None)."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.executescript(SCHEMA_SQL)
    return conn
