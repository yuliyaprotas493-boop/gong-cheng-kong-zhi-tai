"""Isolated SQLite span fixture and explicit test rates."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

import genai_spans

PRICE_MAP = {
    "claude-sonnet-5": {
        "inputPer1M": 3.0,
        "cacheReadPer1M": 0.3,
        "cacheWritePer1M": 3.75,
        "outputPer1M": 15.0,
    },
    "claude-haiku-5-5": {
        "inputPer1M": 1.0,
        "cacheReadPer1M": 0.1,
        "cacheWritePer1M": 1.25,
        "outputPer1M": 5.0,
    },
}


class SpanTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "spans.sqlite3"
        self.conn = genai_spans.open_db(self.db_path)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def row(self, span_id: str):
        return self.conn.execute("SELECT * FROM spans WHERE span_id = ?", (span_id,)).fetchone()

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM spans").fetchone()[0]
