#!/usr/bin/env python3
"""Unit & integration tests for Cutover 2 (dispatch_prompt_hook + dispatch.run_one wiring)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend" / "dispatch"))

import dispatch  # noqa: E402
from backend.context_compiler.dispatch_prompt_hook import compile_dispatch_prompt  # noqa: E402
from backend.context_compiler.prefix_freezer import (  # noqa: E402
    ModelDriftError,
    PrefixCacheViolationError,
    SeatMismatchError,
)


class TestDispatchPromptHookCutover2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        (self.root / "mod.py").write_text("def alpha(x):\n" + "    # pad\n" * 400 + "    return x\n", encoding="utf-8")
        self.cache_db = Path(self.tmp.name) / "cache.sqlite3"
        self.pin_db = Path(self.tmp.name) / "pins.sqlite3"
        self._old_dis = os.environ.pop("CONTEXT_COMPILER_DISABLE", None)
        self._old_root = os.environ.pop("CONTEXT_COMPILER_REPO_ROOT", None)

    def tearDown(self) -> None:
        if self._old_dis is not None:
            os.environ["CONTEXT_COMPILER_DISABLE"] = self._old_dis
        else:
            os.environ.pop("CONTEXT_COMPILER_DISABLE", None)
        if self._old_root is not None:
            os.environ["CONTEXT_COMPILER_REPO_ROOT"] = self._old_root
        else:
            os.environ.pop("CONTEXT_COMPILER_REPO_ROOT", None)
        self.tmp.cleanup()

    def test_legacy_plain_task_passes_through_untouched(self) -> None:
        res = compile_dispatch_prompt({"id": "T-1", "prompt": "plain hello"}, "claude-sonnet-5")
        self.assertFalse(res["compiled"])
        self.assertEqual(res["prompt_text"], "plain hello")

    def test_compiles_repo_map_stabilizes_prefix_and_pins_session(self) -> None:
        t1 = {
            "id": "T-1",
            "seat": "gongbu-1",
            "session_id": "S-42",
            "repo_root": str(self.root),
            "cache_db": str(self.cache_db),
            "pin_db": str(self.pin_db),
            "system_prompt": "You are gongbu-1.",
            "prompt": "2026-12-21T01:00:00Z Fix alpha()",
        }
        t2 = {**t1, "id": "T-2", "prompt": "2026-12-21T01:05:00Z Add test for alpha()"}
        r1 = compile_dispatch_prompt(t1, "claude-sonnet-5")
        r2 = compile_dispatch_prompt(t2, "claude-sonnet-5")
        self.assertTrue(r1["compiled"])
        self.assertEqual(r1["prefix_sha256"], r2["prefix_sha256"])
        self.assertEqual(r1["pin_status"], "created")
        self.assertEqual(r2["pin_status"], "pinned_warm")
        self.assertIn("def alpha(x)", r1["prompt_text"])

        # Mid-session model drift blocked fail-closed
        with self.assertRaises(ModelDriftError):
            compile_dispatch_prompt(t2, "claude-haiku-5-5")

        # Cross-seat hijack of same session blocked fail-closed
        with self.assertRaises(SeatMismatchError):
            compile_dispatch_prompt({**t2, "seat": "gongbu-2"}, "claude-sonnet-5")

    def test_dynamic_timestamp_in_system_prompt_blocks_before_subprocess(self) -> None:
        bad_task = {
            "id": "T-bad",
            "system_prompt": "Now is 2026-12-21T01:00:00Z",
            "prompt": "do work",
        }
        with self.assertRaises(PrefixCacheViolationError):
            compile_dispatch_prompt(bad_task, "claude-sonnet-5")

        with mock.patch.object(dispatch.subprocess, "run") as m_run:
            out = dispatch.run_one(bad_task, "claude-sonnet-5")
        self.assertFalse(out["ok"])
        self.assertIn("Dynamic token", out["tail"])
        m_run.assert_not_called()

    def test_kill_switch_bypasses_compilation(self) -> None:
        os.environ["CONTEXT_COMPILER_DISABLE"] = "1"
        res = compile_dispatch_prompt(
            {"id": "T-3", "system_prompt": "2026-12-21T01:00:00Z", "prompt": "raw"},
            "claude-sonnet-5",
        )
        self.assertFalse(res["compiled"])
        self.assertEqual(res["prompt_text"], "raw")


class BoundaryCases(unittest.TestCase):
    def test_bad_types_and_bool_strings(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        repo = root / "repo"
        repo.mkdir()
        (repo / "sample.py").write_text("def sample(): pass\n", encoding="utf-8")
        base = {
            "id": "T",
            "prompt": "x",
            "repo_root": str(repo),
            "cache_db": str(root / "c2-cache.sqlite3"),
            "pin_db": str(root / "c2-pin.sqlite3"),
        }
        for bad in (None, "abc", True, 0, -1, 1.5):
            with self.assertRaises(ValueError):
                compile_dispatch_prompt({**base, "token_budget": bad}, "m")
        with self.assertRaises(ValueError):
            compile_dispatch_prompt({**base, "focus_files": "src/a.py"}, "m")
        res = compile_dispatch_prompt(
            {**base, "strict_prefix": "false", "session_id": "S",
             "allow_model_override": "false"}, "m")
        self.assertTrue(res["compiled"])

    def test_default_db_outside_repo(self):
        from backend.context_compiler.dispatch_prompt_hook import _default_db
        self.assertNotIn(str(REPO_ROOT), str(_default_db("x.sqlite3")))

    def test_disable_bypasses_import_and_syspath_stable(self):
        import state_io
        old = state_io._CC_PREPARE
        state_io._CC_PREPARE = None
        sys.modules["backend.context_compiler.dispatch_prompt_hook"] = None
        try:
            with mock.patch.dict(os.environ, {"CONTEXT_COMPILER_DISABLE": "1"}):
                self.assertEqual(state_io._prepare_prompt({"prompt": "hi"}, "m"), "hi")
            n = len(sys.path)
            with mock.patch.dict(os.environ, {"CONTEXT_COMPILER_DISABLE": "1"}):
                state_io._prepare_prompt({"prompt": "hi"}, "m")
            self.assertEqual(len(sys.path), n)
        finally:
            del sys.modules["backend.context_compiler.dispatch_prompt_hook"]
            state_io._CC_PREPARE = old


if __name__ == "__main__":
    unittest.main()
