"""Disposable SQLite symbol cache with per-source and extractor fingerprints."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

if __package__:
    from .symbol_extractors import EXTRACTOR_VERSION
else:
    from symbol_extractors import EXTRACTOR_VERSION

CACHE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS symbol_cache (
    rel_path TEXT NOT NULL,
    config_key TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    mode TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    refs_json TEXT NOT NULL,
    PRIMARY KEY (rel_path, config_key)
);
"""
_CACHE_COLUMNS = ["rel_path", "config_key", "sha256", "byte_size", "mode", "summary_text", "refs_json"]


def _config_key(small_file_bytes: int) -> str:
    payload = json.dumps(
        {"extractor_version": EXTRACTOR_VERSION, "small_file_bytes": small_file_bytes},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _connect_cache(p: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        # Probe: a non-SQLite/corrupt file raises DatabaseError here, not later.
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        cols = [r[1] for r in conn.execute("PRAGMA table_info(symbol_cache)").fetchall()]
        if cols and cols != _CACHE_COLUMNS:
            # Legacy schema (no config_key): cached rows were keyed without the
            # config, so they are untrustworthy. Cache is disposable -> rebuild.
            conn.execute("DROP TABLE symbol_cache")
        conn.executescript(CACHE_SCHEMA_SQL)
    except Exception:
        conn.close()
        raise
    return conn


def _open_cache(db_path: str | Path) -> tuple[sqlite3.Connection, bool]:
    """Open cache; on corruption quarantine the bad file and start fresh.

    Returns (conn, recovered). Recovery is safe because every row is
    re-derivable from source + SHA; pins (prefix_freezer) do NOT do this.
    """
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if str(p) == ":memory:":
        return _connect_cache(p), False
    # The cache itself may be renamed on corruption. Coordinate *openers*
    # using a stable, empty sibling that never follows the quarantined inode.
    # BEGIN IMMEDIATE obtains a cross-process reservation without any DDL
    # or inserts. Release before reading sources or writing ordinary rows.
    lock = p.with_name(p.name + ".open-lock")
    with closing(sqlite3.connect(str(lock), timeout=5.0, isolation_level=None)) as gate:
        gate.execute("BEGIN IMMEDIATE")
        return _initialize(p)


def _initialize(p: Path) -> tuple[sqlite3.Connection, bool]:
    # Older processes can still contend during WAL setup. Never quarantine
    # on a busy, read-only, missing, or temporarily unavailable database.
    for delay in (0.01, 0.03, 0.09, 0.27, None):
        try:
            return _connect_cache(p), False
        except sqlite3.DatabaseError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                break
            if delay is None or code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            time.sleep(delay)

    quarantine = p.with_name(p.name + ".corrupt")
    n = 1
    while any(Path(str(quarantine)+tail).exists() for tail in ("", "-wal", "-shm")):
        n += 1
        quarantine = p.with_name(f"{p.name}.corrupt{n}")
    for suffix in ("", "-wal", "-shm"):
        side = Path(str(p) + suffix)
        if side.exists():
            side.replace(Path(str(quarantine) + suffix))
    return _connect_cache(p), True


def lookup(
    conn: sqlite3.Connection, rel: str, config_key: str, raw: bytes
) -> tuple[dict[str, Any] | None, bool]:
    """Return the valid entry, if present, and whether the cached row was corrupt."""
    sha = hashlib.sha256(raw).hexdigest()
    cached = conn.execute(
        "SELECT * FROM symbol_cache WHERE rel_path = ? AND config_key = ? AND sha256 = ?",
        (rel, config_key, sha),
    ).fetchone()
    if cached is None:
        return None, False
    try:
        refs = json.loads(cached["refs_json"])
        if (
            cached["mode"] not in ("raw", "symbols")
            or not isinstance(cached["summary_text"], str)
            or not cached["summary_text"]
            or int(cached["byte_size"]) != len(raw)
            or not isinstance(refs, list)
            or not all(isinstance(r, str) for r in refs)
        ):
            raise ValueError("cache row failed validation")
        item = {
            "rel_path": rel,
            "sha256": sha,
            "byte_size": int(cached["byte_size"]),
            "mode": cached["mode"],
            "summary_text": cached["summary_text"],
            "refs": refs,
        }
        return item, False
    except (ValueError, TypeError, json.JSONDecodeError):
        return None, True


def store(
    conn: sqlite3.Connection, rel: str, config_key: str, item: dict[str, Any]
) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """
            INSERT INTO symbol_cache
                (rel_path, config_key, sha256, byte_size, mode, summary_text, refs_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(rel_path, config_key) DO UPDATE SET
                sha256=excluded.sha256,
                byte_size=excluded.byte_size,
                mode=excluded.mode,
                summary_text=excluded.summary_text,
                refs_json=excluded.refs_json
            """,
            (
                rel,
                config_key,
                item["sha256"],
                item["byte_size"],
                item["mode"],
                item["summary_text"],
                json.dumps(item["refs"]),
            ),
        )
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
