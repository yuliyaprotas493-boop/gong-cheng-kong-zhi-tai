#!/usr/bin/env python3
"""Unit & concurrency tests for genai_spans.py and scripts/hubu_span_report.py.

All pricing is passed explicitly (PRICE_MAP / tmp price_map files) so results
never depend on a price_map.json that happens to sit next to the module.
"""
from __future__ import annotations

import json
import math
import sys
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend" / "orca"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import genai_spans  # noqa: E402
from genai_span_fixture import PRICE_MAP, SpanTestCase
from genai_billing_cases import TestLedgerImport, TestPriceMap
from hubu_report_cases import TestHubuReport


class TestGenaiSpans(SpanTestCase):
    def test_wal_mode_and_hubu_cost_isolation(self) -> None:
        mode = self.conn.execute("PRAGMA journal_mode;").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")

        sid1, ins1 = genai_spans.record_span(
            self.conn,
            seat="gongbu-1",
            task_id="T-101",
            model="claude-sonnet-5",
            input_tokens=100_000,
            cache_read_tokens=400_000,
            cache_write_tokens=0,
            output_tokens=10_000,
            latency_ms=1200,
            price_map=PRICE_MAP,
        )
        self.assertTrue(ins1)
        row1 = self.row(sid1)
        # 0.1M * 3.0 + 0.4M * 0.3 + 0.01M * 15.0 = 0.30 + 0.12 + 0.15 = 0.57
        self.assertAlmostEqual(row1["estimated_cost_usd"], 0.57, places=6)
        self.assertIsNone(row1["actual_cost_usd"])
        self.assertEqual(row1["cost_source"], "price_map_estimate")

        # Unpriced model must never fabricate cost
        sid2, ins2 = genai_spans.record_span(
            self.conn,
            seat="xingbu",
            task_id="T-101",
            model="qwen-max-unpriced",
            input_tokens=50_000,
            output_tokens=2_000,
            latency_ms=800,
            price_map=PRICE_MAP,
        )
        self.assertTrue(ins2)
        row2 = self.row(sid2)
        self.assertIsNone(row2["estimated_cost_usd"])
        self.assertIsNone(row2["actual_cost_usd"])
        self.assertEqual(row2["cost_source"], "unpriced")

        # Explicit empty price map: even a normally-priced model is unpriced,
        # regardless of any price_map.json in the environment.
        sid3, _ = genai_spans.record_span(
            self.conn, seat="xingbu", model="claude-sonnet-5",
            input_tokens=1000, price_map={},
        )
        self.assertEqual(self.row(sid3)["cost_source"], "unpriced")
        self.assertIsNone(self.row(sid3)["estimated_cost_usd"])

    def test_idempotency_and_fail_closed_validation(self) -> None:
        _, first = genai_spans.record_span(
            self.conn, span_id="dup-1", seat="menxia", input_tokens=10, price_map={})
        _, second = genai_spans.record_span(
            self.conn, span_id="dup-1", seat="menxia", input_tokens=999, price_map={})
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(self.count(), 1)
        # First write wins; duplicate content does not overwrite.
        self.assertEqual(self.row("dup-1")["input_tokens"], 10)

        for kwargs in (
            {"seat": "menxia", "input_tokens": -1},
            {"seat": "menxia", "input_tokens": 1.5},
            {"seat": "menxia", "input_tokens": "10"},
            {"seat": "menxia", "input_tokens": True},
            {"seat": "menxia", "latency_ms": -5},
            {"seat": "menxia", "outcome": "fake_green"},
            {"seat": "menxia", "outcome": ["ok"]},
            {"seat": "", "input_tokens": 10},
            {"seat": "   "},
            {"seat": 123},
            {"seat": None},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                genai_spans.record_span(self.conn, price_map={}, **kwargs)
        self.assertEqual(self.count(), 1)

    def test_cost_source_consistency_matrix(self) -> None:
        # Valid combinations.
        valid = [
            # (kwargs, expected_source, est_is_none, act_is_none)
            ({"model": "claude-sonnet-5", "input_tokens": 1000},
             "price_map_estimate", False, True),
            ({"model": "nope", "input_tokens": 1000}, "unpriced", True, True),
            ({"actual_cost_usd": 1.25}, "actual_billed", True, False),
            ({"model": "claude-sonnet-5", "input_tokens": 1000, "actual_cost_usd": 1.25},
             "actual_billed", False, False),  # estimate kept as comparison only
            ({"estimated_cost_usd": 0.5}, "price_map_estimate", False, True),
            ({"estimated_cost_usd": 0.0}, "price_map_estimate", False, True),
            ({"estimated_cost_usd": 0.5, "actual_cost_usd": 0.6}, "actual_billed", False, False),
            ({"model": "claude-sonnet-5", "input_tokens": 1000, "cost_source": "unpriced"},
             "unpriced", True, True),  # explicit unpriced suppresses auto-estimate
            ({"model": "claude-sonnet-5", "input_tokens": 1000,
              "cost_source": "price_map_estimate"}, "price_map_estimate", False, True),
            ({"actual_cost_usd": 2.0, "cost_source": "actual_billed"},
             "actual_billed", True, False),
        ]
        for i, (kwargs, source, est_none, act_none) in enumerate(valid):
            with self.subTest(valid=kwargs):
                sid, inserted = genai_spans.record_span(
                    self.conn, span_id=f"ok-{i}", seat="hubu", price_map=PRICE_MAP, **kwargs)
                self.assertTrue(inserted)
                r = self.row(sid)
                self.assertEqual(r["cost_source"], source)
                self.assertEqual(r["estimated_cost_usd"] is None, est_none)
                self.assertEqual(r["actual_cost_usd"] is None, act_none)

        # Contradictory combinations must be rejected, writing nothing.
        invalid = [
            {"actual_cost_usd": 1.0, "cost_source": "unpriced"},
            {"estimated_cost_usd": 1.0, "cost_source": "unpriced"},
            {"estimated_cost_usd": 1.0, "cost_source": "actual_billed"},
            {"actual_cost_usd": 1.0, "cost_source": "price_map_estimate"},
            {"cost_source": "actual_billed"},
            {"model": "nope", "input_tokens": 10, "cost_source": "price_map_estimate"},
            {"cost_source": "price_map_estimate"},
            {"cost_source": "free"},
            {"cost_source": 42},
            {"cost_source": ["unpriced"]},
        ]
        before = self.count()
        for kwargs in invalid:
            with self.subTest(invalid=kwargs), self.assertRaises(ValueError):
                genai_spans.record_span(self.conn, seat="hubu", price_map=PRICE_MAP, **kwargs)
        self.assertEqual(self.count(), before)

    def test_cost_values_must_be_finite_non_negative_numbers(self) -> None:
        # 10**400: float() overflows; must surface as ValueError, not OverflowError.
        bad_values = [math.nan, math.inf, -math.inf, -0.01, True, False, "1.00", [1.0],
                      10**400, -(10**400)]
        before = self.count()
        for field in ("estimated_cost_usd", "actual_cost_usd"):
            for val in bad_values:
                with self.subTest(field=field, val=repr(val)), self.assertRaises(ValueError):
                    genai_spans.record_span(
                        self.conn, seat="hubu", price_map={}, **{field: val})
        self.assertEqual(self.count(), before)

    def test_huge_int_cost_and_rate_overflow_become_documented_errors(self) -> None:
        # float(10**400) raises OverflowError; the contract is ValueError
        # for cost fields and PriceMapError for price-map rates.
        huge = 10**400
        for field in ("estimated_cost_usd", "actual_cost_usd"):
            with self.subTest(field=field), self.assertRaises(ValueError) as cm:
                genai_spans.record_span(
                    self.conn, seat="hubu", price_map={}, **{field: huge})
            self.assertNotIsInstance(cm.exception, OverflowError)
        with self.assertRaises(genai_spans.PriceMapError) as cm:
            genai_spans.estimate_cost_usd(
                "m", input_tokens=1, price_map={"m": {"inputPer1M": huge}})
        self.assertNotIsInstance(cm.exception, OverflowError)
        self.assertEqual(self.count(), 0)

    def test_text_id_and_meta_validation(self) -> None:
        invalid = [
            {"span_id": ""}, {"span_id": "   "}, {"span_id": 123},
            {"trace_id": ""}, {"trace_id": 123},
            {"parent_span_id": ""}, {"parent_span_id": 123},
            {"rework_of_span_id": " "}, {"rework_of_span_id": []},
            {"task_id": 123}, {"task_id": None},
            {"operation": ""}, {"operation": "  "}, {"operation": 123},
            {"provider": 123}, {"model": 123}, {"error_code": 123},
            {"created_at_utc": ""}, {"created_at_utc": "not-a-date"},
            {"created_at_utc": 1234567890},
            {"meta": "nope"}, {"meta": [("k", "v")]},
            {"meta": {1: "int key"}},
            {"meta": {"bad": object()}},
            {"meta": {"bad": {1, 2, 3}}},
            {"meta": {"bad": math.nan}},
            {"meta": {"bad": math.inf}},
        ]
        for kwargs in invalid:
            with self.subTest(kwargs=repr(kwargs)), self.assertRaises(ValueError):
                genai_spans.record_span(self.conn, seat="hubu", price_map={}, **kwargs)
        self.assertEqual(self.count(), 0)

        # Absurd magnitudes are rejected instead of overflowing SQLite/floats.
        with self.assertRaises(ValueError):
            genai_spans.record_span(
                self.conn, seat="hubu", input_tokens=2**63, price_map={})
        # Offset timestamps normalize to UTC Z form for lexical report filters.
        sid_ts, _ = genai_spans.record_span(
            self.conn, seat="hubu", created_at_utc="2026-12-20T08:00:00+08:00",
            price_map={})
        self.assertEqual(self.row(sid_ts)["created_at_utc"], "2026-12-20T00:00:00.000Z")

        # Valid meta / ids round-trip; ids are stored stripped.
        sid, inserted = genai_spans.record_span(
            self.conn, seat=" hubu ", span_id=" s-1 ", trace_id=" t-1 ",
            meta={"nested": {"a": [1, 2.5, None, True]}}, price_map={})
        self.assertTrue(inserted)
        self.assertEqual(sid, "s-1")
        r = self.row("s-1")
        self.assertEqual(r["seat"], "hubu")
        self.assertEqual(r["trace_id"], "t-1")
        self.assertEqual(json.loads(r["meta_json"]), {"nested": {"a": [1, 2.5, None, True]}})

    def test_concurrent_begin_immediate_writes(self) -> None:
        errors: list[Exception] = []

        def worker(tid: int) -> None:
            c = genai_spans.open_db(self.db_path)
            try:
                for i in range(10):
                    genai_spans.record_span(
                        c,
                        span_id=f"thr-{tid}-{i}",
                        seat=f"gongbu-{tid % 2 + 1}",
                        task_id=f"T-{i}",
                        model="claude-haiku-5-5",
                        input_tokens=1000,
                        cache_read_tokens=4000,
                        output_tokens=200,
                        latency_ms=50 + i,
                        price_map=PRICE_MAP,
                    )
            except Exception as exc:
                errors.append(exc)
            finally:
                c.close()

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(self.count(), 160)

    def test_trace_span_context_manager_ok_and_error(self) -> None:
        with genai_spans.trace_span(
            self.conn, seat="zhongshu-1", task_id="T-200",
            model="claude-sonnet-5", price_map=PRICE_MAP,
        ) as sp:
            sp["input_tokens"] = 2000
            sp["cache_read_tokens"] = 8000
            sp["output_tokens"] = 500

        with self.assertRaises(RuntimeError):
            with genai_spans.trace_span(
                self.conn, seat="zhongshu-1", task_id="T-200",
                model="claude-sonnet-5", price_map=PRICE_MAP,
            ):
                raise RuntimeError("boom")

        rows = self.conn.execute(
            "SELECT outcome, error_code FROM spans ORDER BY rowid").fetchall()
        self.assertEqual(
            [(r["outcome"], r["error_code"]) for r in rows],
            [("ok", ""), ("error", "RuntimeError")],
        )

    def test_trace_span_recording_failure_never_masks_body_exception(self) -> None:
        # Body raises AND ctx is invalid: original exception must win.
        with self.assertRaises(RuntimeError) as caught:
            with genai_spans.trace_span(self.conn, seat="zhongshu-1", price_map={}) as sp:
                sp["input_tokens"] = "not-a-number"
                raise RuntimeError("original failure")
        self.assertIn("original failure", str(caught.exception))
        notes = getattr(caught.exception, "__notes__", [])
        self.assertTrue(any("recording failed" in n for n in notes), notes)
        self.assertEqual(self.count(), 0)

        # Body succeeds but ctx invalid: recording error is visible, no coercion.
        for bad in ({"input_tokens": 1.5}, {"input_tokens": "10"},
                    {"output_tokens": True}, {"meta": "nope"},
                    {"actual_cost_usd": math.nan}, {"outcome": "fake"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                with genai_spans.trace_span(self.conn, seat="zhongshu-1", price_map={}) as sp:
                    sp.update(bad)
        self.assertEqual(self.count(), 0)

        # Invalid static args fail before the body runs.
        ran = []
        with self.assertRaises(ValueError):
            with genai_spans.trace_span(self.conn, seat="", price_map={}):
                ran.append(True)
        self.assertEqual(ran, [])


if __name__ == "__main__":
    unittest.main()
