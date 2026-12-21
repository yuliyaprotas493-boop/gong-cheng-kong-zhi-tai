#!/usr/bin/env python3
"""Unit & integration tests for production Cutover 1 (span_hook.py + dispatch/acp wiring)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend" / "orca"))
sys.path.insert(0, str(REPO_ROOT / "backend" / "dispatch"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import dispatch  # noqa: E402
import genai_spans  # noqa: E402
import hubu_span_report  # noqa: E402
import span_hook  # noqa: E402


class TestSpanHookCutover1(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "live-spans.sqlite3"
        span_hook.reset_degraded_counts()
        self._old_disable = os.environ.pop("GENAI_SPANS_DISABLE", None)
        self._old_db = os.environ.get("GENAI_SPANS_DB")
        os.environ["GENAI_SPANS_DB"] = str(self.db_path)

    def tearDown(self) -> None:
        if self._old_disable is None:
            os.environ.pop("GENAI_SPANS_DISABLE", None)
        else:
            os.environ["GENAI_SPANS_DISABLE"] = self._old_disable
        if self._old_db is None:
            os.environ.pop("GENAI_SPANS_DB", None)
        else:
            os.environ["GENAI_SPANS_DB"] = self._old_db
        self.tmp.cleanup()

    def test_dispatch_batch_wires_into_spans_and_hubu_report(self) -> None:
        tasks = [
            {"id": "T-1", "prompt": "implement feature A"},
            {"id": "T-2", "prompt": "implement feature B"},
        ]
        models = ["claude-sonnet-5"]
        state = {"day": "2026-12-21", "parked": {}, "usage": {}}

        def fake_runner(task, model):
            if task["id"] == "T-1":
                return {
                    "id": "T-1", "model": model, "bucket": "anthropic", "ok": True,
                    "limited": False, "secs": 1.25, "tail": "done", "seat": "gongbu-1",
                    "usage": {"input": 10_000, "cacheRead": 40_000, "output": 1_000},
                }
            return {
                "id": "T-2", "model": model, "bucket": "anthropic", "ok": False,
                "limited": True, "secs": 0.4, "tail": "HTTP 429 FreeUsageLimit", "seat": "gongbu-2",
            }

        results = dispatch.dispatch_batch(
            tasks, models, state,
            runner=fake_runner,
            persist=lambda _: None,
            stagger=0,
            record=lambda r: span_hook.record_dispatch_result(r, db_path=self.db_path),
        )
        self.assertEqual(len(results), 2)

        conn = genai_spans.open_db(self.db_path)
        try:
            rep = hubu_span_report.build_report(conn)
        finally:
            conn.close()
        self.assertEqual(rep["overall"]["calls"], 2)
        self.assertAlmostEqual(rep["by_seat"]["gongbu-1"]["cache_read_hit_rate"], 0.8, places=4)
        self.assertEqual(rep["by_seat"]["gongbu-2"]["error_count"], 1)

    def test_acp_probe_and_kill_switch_and_fail_open(self) -> None:
        sid = span_hook.record_acp_probe(
            {"provider": "gemini", "currentModel": "gemini-3-flash", "ok": True, "sec": 0.82, "stage": "done"},
            db_path=self.db_path,
        )
        self.assertIsNotNone(sid)

        # Kill switch skips writes cleanly
        os.environ["GENAI_SPANS_DISABLE"] = "1"
        sid_off = span_hook.record_acp_probe(
            {"provider": "gemini", "ok": True, "sec": 0.1, "stage": "done"},
            db_path=self.db_path,
        )
        self.assertIsNone(sid_off)
        os.environ.pop("GENAI_SPANS_DISABLE", None)

        # Fail-open on unusable DB path: never raises, increments degraded counter
        bad_path = Path(self.tmp.name) / "not-a-dir"
        bad_path.write_text("file-blocking-dir", encoding="utf-8")
        sid_err = span_hook.record_dispatch_result(
            {"id": "T-err", "ok": False, "secs": 0.1, "tail": "timeout"},
            db_path=bad_path / "child.sqlite3",
        )
        self.assertIsNone(sid_err)
        self.assertTrue(any(k.startswith("record_dispatch_result:") for k in span_hook.degraded_counts()))




class FailOpenOuter(unittest.TestCase):
    def test_bad_types_never_raise(self):
        self.assertIsNone(span_hook.record_dispatch_result({"secs": "x", "usage": []}, db_path="/tmp"))
        self.assertIsNone(span_hook.record_acp_probe({"sec": object()}, db_path="/tmp"))
        self.assertTrue(span_hook.degraded_counts())


class BoundaryCases(unittest.TestCase):
    def test_nan_and_blank_seat_and_bad_usage(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory() as d:
            db = f"{d}/s.db"
            sid = span_hook.record_dispatch_result(
                {"id": "t", "ok": True, "seat": "   ", "secs": float("nan"),
                 "usage": {"foo": 1}}, db_path=db)
            self.assertTrue(sid)
            conn = genai_spans.open_db(db)
            rows = conn.execute("SELECT seat, latency_ms, meta_json FROM spans").fetchall()
            conn.close()
            self.assertEqual(rows[0][0], "dispatch")
            self.assertEqual(rows[0][1], 0)
            self.assertIn('"usage_missing": true', rows[0][2])
            self.assertIn('"seat_known": false', rows[0][2])


if __name__ == "__main__":
    unittest.main()
