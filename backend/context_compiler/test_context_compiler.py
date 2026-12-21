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
    BudgetExceededError,
    PathBoundaryError,
    compile_repo_map,
    extract_file_symbols,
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



class TestBudgetContract(unittest.TestCase):
    """Review must-fix 1: small-file bypass must not blow the token budget."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        self.cache_db = Path(self.tmp.name) / "cache.sqlite3"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_padded(self, name: str, approx_bytes: int) -> Path:
        lines = ["def target_fn(x):"]
        while sum(len(ln) + 1 for ln in lines) < approx_bytes:
            lines.append("    value = 'padding_padding_padding_padding'")
        lines.append("    return x")
        p = self.root / name
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return p

    def test_oversized_small_file_downgraded_to_symbols(self) -> None:
        p = self._write_padded("small_but_long.py", 3000)
        self.assertLessEqual(p.stat().st_size, SMALL_FILE_BYTES)  # raw bypass would fire
        res = compile_repo_map(self.root, token_budget=100, cache_db=self.cache_db)
        self.assertLessEqual(res["map_tokens"], 100)
        self.assertEqual(res["selected_files"], ["small_but_long.py"])  # not silent-empty
        self.assertEqual(res["raw_mode_files"], 0)
        self.assertEqual(res["symbol_mode_files"], 1)
        self.assertIn("small_but_long.py", res["downgraded_files"])
        self.assertNotIn("padding_padding", res["map_text"])
        self.assertIn("def target_fn(x)", res["map_text"])

    def test_huge_caller_threshold_cannot_inflate_map(self) -> None:
        self._write_padded("big.py", 20000)
        res = compile_repo_map(
            self.root, token_budget=200, small_file_bytes=1_000_000, cache_db=self.cache_db
        )
        self.assertLessEqual(res["map_tokens"], 200)
        self.assertEqual(res["raw_mode_files"], 0)
        self.assertIn("big.py", res["downgraded_files"])

    def test_budget_smaller_than_first_file_truncates_with_marker(self) -> None:
        body = "\n".join(f"def fn_{i}(a, b, c):\n    return a + b + c\n" for i in range(40))
        (self.root / "many.py").write_text(body, encoding="utf-8")
        res = compile_repo_map(self.root, token_budget=40, small_file_bytes=0)
        self.assertLessEqual(res["map_tokens"], 40)
        self.assertEqual(res["selected_files"], ["many.py"])
        self.assertEqual(res["truncated_files"], ["many.py"])
        self.assertEqual(res["budget_status"], "truncated")
        self.assertIn("[truncated to fit token budget]", res["map_text"])

    def test_budget_zero_and_negative_are_identifiable_errors(self) -> None:
        (self.root / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
        with self.assertRaises(BudgetExceededError) as ctx:
            compile_repo_map(self.root, token_budget=0)
        self.assertEqual(ctx.exception.token_budget, 0)
        self.assertEqual(ctx.exception.total_scanned_files, 1)
        with self.assertRaises(BudgetExceededError):
            compile_repo_map(self.root, token_budget=-5)

    def test_budget_zero_empty_repo_returns_empty_map(self) -> None:
        res = compile_repo_map(self.root, token_budget=0)
        self.assertEqual(res["map_text"], "")
        self.assertEqual(res["selected_files"], [])
        self.assertEqual(res["total_scanned_files"], 0)

    def test_budget_too_small_for_header_raises(self) -> None:
        (self.root / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
        with self.assertRaises(BudgetExceededError):
            compile_repo_map(self.root, token_budget=3)

    def test_budget_invariant_sweep(self) -> None:
        self._write_padded("x.py", 3000)
        (self.root / "y.py").write_text("def y():\n    return 2\n", encoding="utf-8")
        for budget in (5, 15, 25, 40, 80, 160, 500, 5000):
            try:
                res = compile_repo_map(self.root, token_budget=budget, cache_db=self.cache_db)
            except BudgetExceededError:
                continue
            self.assertLessEqual(res["map_tokens"], budget, f"budget={budget}")
            self.assertTrue(res["selected_files"], f"budget={budget} silent empty")


class TestCacheConfigKey(unittest.TestCase):
    """Review must-fix 2: cache key must include result-affecting config."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        self.cache_db = Path(self.tmp.name) / "cache.sqlite3"
        lines = ["def cached_fn(x):"] + ["    v = 'cache_padding_line'"] * 60 + ["    return x"]
        (self.root / "mod.py").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_same_file_different_threshold_not_stale(self) -> None:
        r_raw = compile_repo_map(self.root, token_budget=5000, small_file_bytes=4096,
                                 cache_db=self.cache_db)
        self.assertEqual(r_raw["raw_mode_files"], 1)
        self.assertIn("cache_padding_line", r_raw["map_text"])

        r_sym = compile_repo_map(self.root, token_budget=5000, small_file_bytes=100,
                                 cache_db=self.cache_db)
        self.assertEqual(r_sym["cache_misses"], 1)  # not a stale hit
        self.assertEqual(r_sym["symbol_mode_files"], 1)
        self.assertNotIn("cache_padding_line", r_sym["map_text"])

        r_raw2 = compile_repo_map(self.root, token_budget=5000, small_file_bytes=4096,
                                  cache_db=self.cache_db)
        self.assertEqual(r_raw2["cache_hits"], 1)  # original config still cached
        self.assertEqual(r_raw2["raw_mode_files"], 1)

    def test_legacy_cache_schema_rebuilt(self) -> None:
        import sqlite3
        conn = sqlite3.connect(str(self.cache_db))
        conn.executescript(
            "CREATE TABLE symbol_cache (rel_path TEXT PRIMARY KEY, sha256 TEXT NOT NULL,"
            " byte_size INTEGER NOT NULL, mode TEXT NOT NULL, summary_text TEXT NOT NULL,"
            " refs_json TEXT NOT NULL);"
        )
        conn.execute("INSERT INTO symbol_cache VALUES ('mod.py','deadbeef',1,'raw','STALE','[]')")
        conn.commit()
        conn.close()
        res = compile_repo_map(self.root, token_budget=5000, cache_db=self.cache_db)
        self.assertNotIn("STALE", res["map_text"])
        self.assertEqual(res["cache_misses"], 1)

    def test_corrupt_cache_row_recovered(self) -> None:
        import sqlite3
        compile_repo_map(self.root, token_budget=5000, cache_db=self.cache_db)
        conn = sqlite3.connect(str(self.cache_db))
        conn.execute("UPDATE symbol_cache SET refs_json = 'not-json{'")
        conn.commit()
        conn.close()
        res = compile_repo_map(self.root, token_budget=5000, cache_db=self.cache_db)
        self.assertGreaterEqual(res["cache_corrupt_recovered"], 1)
        self.assertIn("cached_fn", res["map_text"])
        res2 = compile_repo_map(self.root, token_budget=5000, cache_db=self.cache_db)
        self.assertEqual(res2["cache_hits"], 1)  # row repaired

    def test_corrupt_cache_file_quarantined_and_rebuilt(self) -> None:
        self.cache_db.write_bytes(b"this is not sqlite at all" * 10)
        res = compile_repo_map(self.root, token_budget=5000, cache_db=self.cache_db)
        self.assertIn("cached_fn", res["map_text"])
        self.assertGreaterEqual(res["cache_corrupt_recovered"], 1)
        self.assertTrue(Path(str(self.cache_db) + ".corrupt").exists())

    def test_concurrent_compile_same_cache(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        for i in range(10):
            (self.root / f"m{i}.py").write_text(f"def f{i}():\n    return {i}\n", encoding="utf-8")
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                lambda _: compile_repo_map(self.root, token_budget=5000, cache_db=self.cache_db),
                range(4),
            ))
        self.assertTrue(all(r["total_scanned_files"] == 11 for r in results))
        self.assertEqual(len({r["map_text"] for r in results}), 1)


class TestPathBoundary(unittest.TestCase):
    """Review must-fix 3: include_subdirs/focus_files confined to repo root."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "repo"
        (self.root / "sub").mkdir(parents=True)
        (self.root / "entry.py").write_text("def entry():\n    return 1\n", encoding="utf-8")
        (self.root / "sub" / "a.py").write_text("def a():\n    return 2\n", encoding="utf-8")
        self.outside = self.base / "outside"
        self.outside.mkdir()
        (self.outside / "secret.py").write_text("def secret():\n    return 'OUTSIDE'\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_include_subdirs_rejects_escape_and_absolute(self) -> None:
        for bad in ("../outside", "..", "/etc", "sub/../../outside", "C:\\outside", "\\\\share\\x"):
            with self.assertRaises(PathBoundaryError, msg=bad):
                compile_repo_map(self.root, include_subdirs=[bad])

    def test_focus_files_rejects_escape_and_absolute(self) -> None:
        for bad in ("../outside/secret.py", "/etc/passwd.py", "sub\\..\\..\\outside\\secret.py"):
            with self.assertRaises(PathBoundaryError, msg=bad):
                compile_repo_map(self.root, focus_files=[bad])

    def test_symlink_dir_escape_rejected_and_not_scanned(self) -> None:
        (self.root / "linkdir").symlink_to(self.outside, target_is_directory=True)
        res = compile_repo_map(self.root, token_budget=5000)
        self.assertNotIn("OUTSIDE", res["map_text"])
        self.assertIn("linkdir", res["skipped_symlinks"])
        with self.assertRaises(PathBoundaryError):
            compile_repo_map(self.root, include_subdirs=["linkdir"])

    def test_symlink_file_escape_skipped_and_focus_rejected(self) -> None:
        (self.root / "evil.py").symlink_to(self.outside / "secret.py")
        res = compile_repo_map(self.root, token_budget=5000)
        self.assertNotIn("OUTSIDE", res["map_text"])
        self.assertIn("evil.py", res["skipped_symlinks"])
        with self.assertRaises(PathBoundaryError):
            compile_repo_map(self.root, focus_files=["evil.py"])

    def test_include_subdirs_inrepo_symlink_dir_rejected_not_scanned(self) -> None:
        # Regression (复核 GPT63): resolving include_subdirs first erased the
        # link's identity, so an in-repo symlink dir was scanned as its target.
        (self.root / "link_in").symlink_to("sub", target_is_directory=True)
        res = compile_repo_map(self.root, token_budget=5000)
        self.assertIn("link_in", res["skipped_symlinks"])
        self.assertEqual(res["total_scanned_files"], 2)  # entry.py + sub/a.py, no dup
        for inc in ("link_in", "link_in/a.py", "./link_in"):
            with self.assertRaises(PathBoundaryError, msg=inc) as ctx:
                compile_repo_map(self.root, include_subdirs=[inc], token_budget=5000)
            self.assertIn("link_in", str(ctx.exception), inc)  # link named, not silent
        with self.assertRaises(PathBoundaryError):
            compile_repo_map(self.root, focus_files=["link_in/a.py"], token_budget=5000)
        # Naming the real path explicitly still works.
        res2 = compile_repo_map(self.root, include_subdirs=["sub"], token_budget=5000)
        self.assertEqual(res2["selected_files"], ["sub/a.py"])

    def test_include_subdirs_symlink_file_rejected_not_read(self) -> None:
        (self.root / "linkfile.py").symlink_to("sub/a.py")
        (self.root / "sub" / "linked.py").symlink_to("../entry.py")
        res = compile_repo_map(self.root, token_budget=5000)
        self.assertIn("linkfile.py", res["skipped_symlinks"])
        self.assertIn("sub/linked.py", res["skipped_symlinks"])
        self.assertEqual(res["total_scanned_files"], 2)
        for inc in ("linkfile.py", "sub/linked.py"):
            with self.assertRaises(PathBoundaryError, msg=inc) as ctx:
                compile_repo_map(self.root, include_subdirs=[inc], token_budget=5000)
            self.assertIn(inc, str(ctx.exception), inc)
        with self.assertRaises(PathBoundaryError):
            compile_repo_map(self.root, focus_files=["linkfile.py"], token_budget=5000)
        # Explicit include of a real file (not a link) keeps working.
        res2 = compile_repo_map(self.root, include_subdirs=["sub/a.py"], token_budget=5000)
        self.assertEqual(res2["selected_files"], ["sub/a.py"])

    def test_broken_symlink_listed_and_explicit_include_rejected(self) -> None:
        (self.root / "broken.py").symlink_to("no_such_file.py")
        (self.root / "broken_dir").symlink_to("no_such_dir", target_is_directory=True)
        res = compile_repo_map(self.root, token_budget=5000)
        self.assertIn("broken.py", res["skipped_symlinks"])
        self.assertIn("broken_dir", res["skipped_symlinks"])
        self.assertEqual(res["total_scanned_files"], 2)
        for inc in ("broken.py", "broken_dir", "broken_dir/a.py"):
            with self.assertRaises(PathBoundaryError, msg=inc):
                compile_repo_map(self.root, include_subdirs=[inc], token_budget=5000)

    def test_focus_normalization_variants(self) -> None:
        for focus in ("./entry.py", "sub//a.py", "sub\\a.py", "sub/./a.py"):
            res = compile_repo_map(self.root, focus_files=[focus], token_budget=5000)
            self.assertEqual(res["ignored_focus_files"], [], focus)

    def test_include_subdirs_restricts_and_dedupes(self) -> None:
        res = compile_repo_map(self.root, include_subdirs=["sub", "./sub"], token_budget=5000)
        self.assertEqual(res["total_scanned_files"], 1)
        self.assertEqual(res["selected_files"], ["sub/a.py"])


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
