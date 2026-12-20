#!/usr/bin/env python3
"""Adversarial & performance tests for permanent_locks v2."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import permanent_locks as pl


class TestPermanentLocksV2(unittest.TestCase):
    def test_single_pass_auto_tighten_and_growth_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "scripts").mkdir()
            legacy = root / "scripts" / "old_big.py"
            legacy.write_text("x = 1\n" * 450, encoding="utf-8")
            rf = root / "docs" / "size-ratchet.json"
            rf.write_text(json.dumps(pl.generate_size_ratchet(root)), encoding="utf-8")

            # +1 line -> BLOCKED
            legacy.write_text("x = 1\n" * 451, encoding="utf-8")
            res_grow = pl.run_single_pass_locks(root, ratchet_file=rf, changed_only=False)
            self.assertFalse(res_grow["ok"])
            self.assertEqual(res_grow["violations"][0]["code"], "legacy_file_grew")

            # Shrink below 400 lines with auto_tighten -> permanently removed from legacy_ceilings!
            legacy.write_text("x = 1\n" * 350, encoding="utf-8")
            res_shrink = pl.run_single_pass_locks(root, ratchet_file=rf, changed_only=False, auto_tighten=True)
            self.assertTrue(res_shrink["ok"])
            self.assertEqual(len(res_shrink["tightened"]), 1)
            updated = json.loads(rf.read_text(encoding="utf-8"))
            self.assertNotIn("scripts/old_big.py", updated["legacy_ceilings"])

    def test_ts_diff_ignores_comments_and_strings_blocks_real_any(self) -> None:
        # Comments and strings mentioning `: any` must NOT false-trigger!
        safe_diff = (
            "+++ b/src/tabs/overview/Card.tsx\n"
            "+// previously s: any, now strongly typed\n"
            '+const note = "do not use : any here";\n'
            "+const count: number = 14;\n"
        )
        self.assertTrue(pl.check_ts_diff_ratchet(ROOT, diff_text=safe_diff, added_paths=["src/tabs/overview/Card.tsx"])["ok"])

        # Real `: any` and mechanical chunk name -> BLOCKED
        bad_diff = "+++ b/src/tabs/overview/Card.tsx\n+const bag: any = {};\n"
        res_bad = pl.check_ts_diff_ratchet(ROOT, diff_text=bad_diff, added_paths=["src/app/chunk99-x.tsx"])
        self.assertFalse(res_bad["ok"])
        codes = {v["code"] for v in res_bad["violations"]}
        self.assertIn("ts_explicit_any_added", codes)
        self.assertIn("forbidden_mechanical_chunk_name", codes)

    def test_archive_guard_blocks_direct_reads(self) -> None:
        with self.assertRaises(PermissionError):
            pl.assert_worker_read_allowed("docs/AGENTS-全文归档-20261220.md")
        pl.assert_worker_read_allowed("AGENTS.md")

    def test_real_repo_fast_and_full_pass(self) -> None:
        fast = pl.run_single_pass_locks(ROOT, changed_only=True)
        self.assertTrue(fast["ok"])
        self.assertLess(fast["elapsed_ms"], 100.0)
        full = pl.run_single_pass_locks(ROOT, changed_only=False)
        self.assertTrue(full["ok"])


if __name__ == "__main__":
    unittest.main()
