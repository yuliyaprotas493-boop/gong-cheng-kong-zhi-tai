"""Budget, cache and path boundary cases loaded by test_context_compiler."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.context_compiler.symbol_map import (
    SMALL_FILE_BYTES,
    BudgetExceededError,
    PathBoundaryError,
    compile_repo_map,
    estimate_tokens,
)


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

    def test_summaries_are_consumed_from_the_scan_even_after_source_edits(self):
        from unittest.mock import patch
        from backend.context_compiler import symbol_map
        original = symbol_map.rank_files
        file = self.root / "focus.py"
        file.write_text("# old 👋\n")
        for i in range(300):
            (self.root / f"file{i}.py").write_text("#" + "x"*4000 + "😊\n")

        def replace(entries, focus):
            self.assertTrue(all("summary_text" not in item for item in entries.values()))
            file.write_text("# new 👋\n")
            return original(entries, focus)

        with patch.object(symbol_map, "rank_files", replace):
            data = compile_repo_map(self.root, focus_files=["focus.py"], token_budget=256)
        self.assertIn("old 👋", data["map_text"])
        self.assertNotIn("new 👋", data["map_text"])
        self.assertEqual(len(data["downgraded_files"]), 300)

    def test_truncate_tracks_the_original_whole_string_estimate(self):
        from backend.context_compiler.symbol_budget import _truncate_block, _TRUNC_MARKER
        lines = ["=== mixed.py ==="] + ["a"*i + "汉字🐍" for i in range(30)]
        for limit in range(20, 380, 7):
            eligible = ["\n".join(lines[:n] + [_TRUNC_MARKER]) for n in range(1, len(lines)+1)]
            expected = [text for text in eligible if estimate_tokens(text) <= limit]
            self.assertEqual(_truncate_block("\n".join(lines), limit, rel="mixed.py", total=1), expected[-1])

    def test_ranked_prefix_matches_whole_text_estimate(self) -> None:
        from backend.context_compiler.symbol_budget import ranked_prefix

        blocks = ["a", "中文", "😀", "ßX", "ab", "a" * 80]
        prefixes = ["\n\n".join(blocks[:k]) for k in range(len(blocks) + 1)]
        for budget in range(estimate_tokens(prefixes[-1]) + 2):
            expected = max(i for i, text in enumerate(prefixes) if estimate_tokens(text) <= budget)
            self.assertEqual(ranked_prefix(iter(blocks), budget), (expected, prefixes[expected]))

    def test_ranked_prefix_stops_at_first_overflow(self) -> None:
        from backend.context_compiler.symbol_budget import ranked_prefix

        def blocks():
            yield "aaaa"
            yield "b"
            self.fail("should not inspect blocks after the prefix exceeded the budget")

        self.assertEqual(ranked_prefix(blocks(), 1), (1, "aaaa"))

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
        with self.assertRaises(BudgetExceededError) as ctx:
            compile_repo_map(self.root, token_budget=5, cache_db=self.cache_db)
        self.assertEqual(ctx.exception.token_budget, 5)
        self.assertEqual(ctx.exception.total_scanned_files, 2)
        for budget in (15, 25, 40, 80, 160, 500, 5000):
            res = compile_repo_map(self.root, token_budget=budget, cache_db=self.cache_db)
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

    def test_concurrent_quarantine_moves_only_the_original_payload(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        corrupt = b"not sqlite" * 100
        self.cache_db.write_bytes(corrupt)
        previous = Path(str(self.cache_db) + ".corrupt-wal")
        previous.write_bytes(b"preserve")
        barrier = threading.Barrier(8, timeout=10)

        def read(_):
            barrier.wait()
            return compile_repo_map(self.root, cache_db=self.cache_db)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(read, range(8)))
        self.assertEqual(sum(row["cache_corrupt_recovered"] for row in results), 1)
        self.assertEqual(len({row["map_text"] for row in results}), 1)
        self.assertEqual(Path(str(self.cache_db) + ".corrupt2").read_bytes(), corrupt)
        self.assertEqual(previous.read_bytes(), b"preserve")
        self.assertEqual(compile_repo_map(self.root, cache_db=self.cache_db)["cache_hits"], 1)

    def test_cache_lock_does_not_quarantine_valid_cache(self) -> None:
        import sqlite3
        from unittest.mock import patch
        from backend.context_compiler import symbol_cache

        compile_repo_map(self.root, cache_db=self.cache_db)
        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with patch.object(symbol_cache, "_connect_cache", side_effect=busy), patch.object(
            symbol_cache.time, "sleep"
        ):
            with self.assertRaises(sqlite3.OperationalError):
                compile_repo_map(self.root, cache_db=self.cache_db)
        self.assertFalse(Path(str(self.cache_db) + ".corrupt").exists())
        self.assertEqual(compile_repo_map(self.root, cache_db=self.cache_db)["cache_hits"], 1)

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
        self.assertTrue(all(r["cache_corrupt_recovered"] == 0 for r in results))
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
