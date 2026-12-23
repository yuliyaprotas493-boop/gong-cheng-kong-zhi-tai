#!/usr/bin/env python3
"""Unit tests for symbol_map.py and prefix_freezer.py (Wave 1 / Step 2)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend.context_compiler.prefix_freezer import (  # noqa: E402
    ModelDriftError,
    PinStoreCorruptedError,
    PrefixCacheViolationError,
    PrefixChangedError,
    SeatMismatchError,
    assemble_prompt_blocks,
    lint_static_prefix,
    pin_session_model,
)
from backend.context_compiler.symbol_map import (  # noqa: E402
    SMALL_FILE_BYTES,
    compile_repo_map,
    extract_file_symbols,
)
from backend.context_compiler.symbol_map_cases import (  # noqa: E402
    TestBudgetContract,
    TestCacheConfigKey,
    TestPathBoundary,
)


class TestContextCompiler(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        self.cache_db = Path(self.tmp.name) / "cache.sqlite3"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_small_file_bypass_and_large_file_compression(self) -> None:
        tiny = b"def add(a, b):\n    return a + b\n"
        r_tiny = extract_file_symbols("tiny.py", tiny)
        self.assertEqual(r_tiny["mode"], "raw")
        self.assertIn("return a + b", r_tiny["summary_text"])

        # Large file (> 4KB) should compress to symbol signatures with >75% savings
        body_lines = [f"def handler_{i}(req, ctx):\n" + "    x = 'padding_logic_line'\n" * 12 + "    return x\n" for i in range(18)]
        large = "\n".join(body_lines).encode("utf-8")
        self.assertGreater(len(large), SMALL_FILE_BYTES)
        r_large = extract_file_symbols("large.py", large)
        self.assertEqual(r_large["mode"], "symbols")
        self.assertIn("def handler_0(req, ctx)", r_large["summary_text"])
        self.assertLess(len(r_large["summary_text"]), len(large) * 0.25)

    def test_pagerank_focus_budget_and_sqlite_cache_hits(self) -> None:
        (self.root / "core.py").write_text("def core_op(x):\n" + "    # pad\n" * 600 + "    return x\n", encoding="utf-8")
        (self.root / "entry.py").write_text("import core\ndef run():\n    return core.core_op(1)\n", encoding="utf-8")
        (self.root / "unrelated.py").write_text("def orphan():\n    return 0\n", encoding="utf-8")

        res1 = compile_repo_map(self.root, focus_files=["entry.py"], token_budget=600, cache_db=self.cache_db)
        self.assertEqual(res1["cache_misses"], 3)
        self.assertEqual(res1["cache_hits"], 0)
        self.assertLessEqual(res1["map_tokens"], 600)
        # entry.py (focus) and core.py (referenced by entry.py) must outrank unrelated.py
        self.assertEqual(res1["selected_files"][0], "entry.py")
        self.assertIn("core.py", res1["selected_files"][:2])

        res2 = compile_repo_map(self.root, focus_files=["entry.py"], token_budget=600, cache_db=self.cache_db)
        self.assertEqual(res2["cache_hits"], 3)
        self.assertEqual(res2["cache_misses"], 0)
        self.assertEqual(res1["map_text"], res2["map_text"])

    def test_prefix_freezer_blocks_dynamic_tokens_and_stabilizes_hash(self) -> None:
        with self.assertRaises(PrefixCacheViolationError):
            assemble_prompt_blocks(
                tools_spec="tool: bash",
                system_prompt="Current time is 2026-12-20T21:00:00Z. You are gongbu-1.",
                static_repo_map="=== a.py ===",
                dynamic_task_tail="Fix bug #1",
                strict=True,
            )

        b1 = assemble_prompt_blocks(
            tools_spec="tool: bash",
            system_prompt="You are gongbu-1.",
            static_repo_map="=== a.py ===",
            dynamic_task_tail="Now 2026-12-20T21:00:00Z: Fix bug #1",
            strict=True,
        )
        b2 = assemble_prompt_blocks(
            tools_spec="tool: bash",
            system_prompt="You are gongbu-1.",
            static_repo_map="=== a.py ===",
            dynamic_task_tail="Now 2026-12-20T21:05:00Z: Fix bug #2",
            strict=True,
        )
        # Timestamps in dynamic tail are fine; frozen prefix hash stays 100% identical
        self.assertEqual(b1["prefix_sha256"], b2["prefix_sha256"])

    def test_session_model_pinning_prevents_mid_session_drift(self) -> None:
        pin_db = Path(self.tmp.name) / "pins.sqlite3"
        r1 = pin_session_model(pin_db, session_id="S-1", seat="gongbu-1", model="claude-sonnet-5", prefix_sha256="abc")
        self.assertEqual(r1["status"], "created")

        r2 = pin_session_model(pin_db, session_id="S-1", seat="gongbu-1", model="claude-sonnet-5", prefix_sha256="abc")
        self.assertEqual(r2["status"], "pinned_warm")

        with self.assertRaises(ModelDriftError):
            pin_session_model(pin_db, session_id="S-1", seat="gongbu-1", model="claude-haiku-5-5", prefix_sha256="abc")

        r3 = pin_session_model(
            pin_db, session_id="S-1", seat="gongbu-1", model="claude-haiku-5-5", prefix_sha256="abc", allow_override=True
        )
        self.assertEqual(r3["status"], "overridden")


class TestDynamicDetection(unittest.TestCase):
    """Review must-fix 4: expanded rules + heuristic semantics labelled."""

    def assert_flagged(self, text: str) -> None:
        self.assertTrue(lint_static_prefix(text), f"not flagged: {text!r}")
        with self.assertRaises(PrefixCacheViolationError, msg=text):
            assemble_prompt_blocks(tools_spec="t", system_prompt=text,
                                   static_repo_map="", dynamic_task_tail="x", strict=True)

    def test_timestamp_variants(self) -> None:
        for text in (
            "at 1999-01-01T00:00:00 done",
            "at 2035-06-15 08:30:00 done",
            "at 2026/12/21 14:00 done",
            "Mon, 21 Dec 2026 14:00:00 GMT",
            "epoch=123456789",
            "timestamp: 1766300000",
            "Current time is noon",
            "Today is Monday",
        ):
            self.assert_flagged(text)

    def test_random_id_and_key_variants(self) -> None:
        for text in (
            "requestId: abc123",
            "Request-ID: abc123",
            "TRACE_ID=abc123",
            "sessionId=abc123",
            "correlation-id: abc123",
            "currentTime: noon",
            "id: 01ARZ3NDEKTSV4RRFFQ69G5FAV",          # ULID
            "token: aB3dEf6hIjKlMnOpQrStUv",            # labelled random
            "hash: 0123456789abcdef0123456789abcdef",   # labelled 32-hex
            "build 0123456789abcdef0123456789abcdef01234567",  # git-sha-like
            "uuid 123e4567-e89b-12d3-a456-426614174000",
        ):
            self.assert_flagged(text)

    def test_clean_prefix_passes_and_heuristic_labelled(self) -> None:
        res = assemble_prompt_blocks(
            tools_spec="tool: bash", system_prompt="You are gongbu-1. Be careful.",
            static_repo_map="=== a.py [symbols 1] ===\n  def a()",
            dynamic_task_tail="requestId: abc123 fix it", strict=True,
        )
        self.assertEqual(res["violations"], [])
        self.assertTrue(res["lint_is_heuristic"])

    def test_non_strict_reports_violations(self) -> None:
        res = assemble_prompt_blocks(
            tools_spec="t", system_prompt="requestId: abc123",
            static_repo_map="", dynamic_task_tail="x", strict=False,
        )
        self.assertTrue(res["violations"])


class TestPinHardening(unittest.TestCase):
    """Production-adjacent: seat mismatch, prefix policy, corrupt store, races."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.pin_db = Path(self.tmp.name) / "pins.sqlite3"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _pin(self, **kw):
        base = dict(session_id="S-1", seat="gongbu-1", model="model-a", prefix_sha256="aaa")
        base.update(kw)
        return pin_session_model(self.pin_db, **base)

    def test_seat_mismatch_rejected_even_same_model(self) -> None:
        self._pin()
        with self.assertRaises(SeatMismatchError):
            self._pin(seat="xingbu-1")
        # explicit migration via override, then new seat is warm, old is not
        r = self._pin(seat="xingbu-1", allow_override=True)
        self.assertEqual(r["status"], "overridden")
        self.assertEqual(self._pin(seat="xingbu-1")["status"], "pinned_warm")
        with self.assertRaises(SeatMismatchError):
            self._pin(seat="gongbu-1")

    def test_prefix_change_policies(self) -> None:
        self._pin()
        self.assertEqual(self._pin(prefix_sha256="bbb")["status"], "pinned_prefix_changed")
        with self.assertRaises(PrefixChangedError):
            self._pin(prefix_sha256="bbb", prefix_change_policy="reject")
        r = self._pin(prefix_sha256="bbb", prefix_change_policy="rebuild")
        self.assertEqual(r["status"], "prefix_rebuilt")
        self.assertEqual(self._pin(prefix_sha256="bbb")["status"], "pinned_warm")
        with self.assertRaises(ValueError):
            self._pin(prefix_change_policy="bogus")  # type: ignore[arg-type]

    def test_empty_identity_fields_rejected(self) -> None:
        for kw in (dict(seat=" "), dict(prefix_sha256=""), dict(session_id=""), dict(model="")):
            with self.assertRaises(ValueError, msg=str(kw)):
                self._pin(**kw)

    def test_corrupt_pin_store_fails_loudly_not_silently_reset(self) -> None:
        self.pin_db.write_bytes(b"garbage-not-sqlite" * 10)
        before = self.pin_db.read_bytes()
        with self.assertRaises(PinStoreCorruptedError):
            self._pin()
        self.assertEqual(self.pin_db.read_bytes(), before)  # pins not discarded

    def _make_legacy_pin_db(self, ddl: str, insert: str | None = None) -> None:
        import sqlite3
        conn = sqlite3.connect(str(self.pin_db))
        conn.execute(ddl)
        if insert:
            conn.execute(insert)
        conn.commit()
        conn.close()

    def test_legacy_pin_table_missing_seat_migrated(self) -> None:
        # Regression (复核 GPT63): CREATE TABLE IF NOT EXISTS left a seat-less
        # legacy table untouched and pinning leaked sqlite3.OperationalError.
        self._make_legacy_pin_db(
            "CREATE TABLE session_model_pins (session_id TEXT PRIMARY KEY,"
            " model TEXT NOT NULL, prefix_sha256 TEXT NOT NULL,"
            " pinned_at_utc TEXT NOT NULL)",
            "INSERT INTO session_model_pins VALUES ('S-old', 'model-a', 'aaa', 't0')",
        )
        # New sessions pin fine after in-place migration.
        self.assertEqual(self._pin(session_id="S-new")["status"], "created")
        # The legacy row keeps its model/prefix pin but its seat is unknown
        # (''), so no caller may silently claim it...
        with self.assertRaises(SeatMismatchError):
            self._pin(session_id="S-old")
        # ...until an explicit override assigns the seat; then it is warm
        # and model drift is still enforced.
        r = self._pin(session_id="S-old", allow_override=True)
        self.assertEqual(r["status"], "overridden")
        self.assertEqual(self._pin(session_id="S-old")["status"], "pinned_warm")
        with self.assertRaises(ModelDriftError):
            self._pin(session_id="S-old", model="model-b")

    def test_incompatible_pin_table_raises_corrupted_not_operational(self) -> None:
        import sqlite3
        cases = (
            # missing seat AND model: not migratable without inventing data
            "CREATE TABLE session_model_pins (session_id TEXT PRIMARY KEY,"
            " prefix_sha256 TEXT NOT NULL, pinned_at_utc TEXT NOT NULL)",
            # seat present but prefix missing
            "CREATE TABLE session_model_pins (session_id TEXT PRIMARY KEY,"
            " seat TEXT NOT NULL, model TEXT NOT NULL, pinned_at_utc TEXT NOT NULL)",
            # extra NOT NULL column without default: inserts could never pass
            "CREATE TABLE session_model_pins (session_id TEXT PRIMARY KEY,"
            " seat TEXT NOT NULL, model TEXT NOT NULL, prefix_sha256 TEXT NOT NULL,"
            " pinned_at_utc TEXT NOT NULL, tenant TEXT NOT NULL)",
        )
        for ddl in cases:
            if self.pin_db.exists():
                self.pin_db.unlink()
            self._make_legacy_pin_db(ddl)

            def _cols() -> list[str]:
                conn = sqlite3.connect(str(self.pin_db))
                try:
                    return [r[1] for r in conn.execute(
                        "PRAGMA table_info(session_model_pins)")]
                finally:
                    conn.close()

            cols_before = _cols()
            with self.assertRaises(PinStoreCorruptedError, msg=ddl) as ctx:
                self._pin()
            self.assertNotIsInstance(ctx.exception, sqlite3.OperationalError)
            self.assertEqual(_cols(), cols_before)  # untouched for the operator

    def test_pin_startup_retries_only_transient_wal_contention(self):
        import sqlite3
        from unittest.mock import Mock, patch
        from backend.context_compiler import prefix_freezer as freezer

        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY | (1 << 8)
        corrupt = sqlite3.DatabaseError("not a database")
        corrupt.sqlite_errorcode = sqlite3.SQLITE_NOTADB
        with patch.object(freezer.time, "sleep") as delay:
            conn = Mock()
            conn.execute.side_effect = [busy, Mock()]
            freezer._enable_wal(conn)
            self.assertEqual(conn.execute.call_count, 2)
            delay.assert_called_once()
            for exc, attempts in ((busy, 5), (corrupt, 1)):
                conn = Mock()
                conn.execute.side_effect = exc
                with self.assertRaises(sqlite3.DatabaseError) as raised:
                    freezer._enable_wal(conn)
                self.assertIs(raised.exception, exc)
                self.assertEqual(conn.execute.call_count, attempts)
                self.assertTrue(all(call.args[0] == "PRAGMA journal_mode=WAL;"
                                    for call in conn.execute.call_args_list))

    def test_concurrent_pin_single_winner(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        def attempt(i: int) -> str:
            try:
                return pin_session_model(
                    self.pin_db, session_id="race", seat="gongbu-1",
                    model=f"model-{i}", prefix_sha256="aaa",
                )["status"]
            except ModelDriftError:
                return "drift-rejected"

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(8)))
        self.assertEqual(results.count("created"), 1)
        self.assertEqual(results.count("drift-rejected"), 7)

if __name__ == "__main__":
    unittest.main()
