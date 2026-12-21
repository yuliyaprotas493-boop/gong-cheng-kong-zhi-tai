#!/usr/bin/env python3
"""Unit & concurrency tests for genai_spans.py and scripts/hubu_span_report.py.

All pricing is passed explicitly (PRICE_MAP / tmp price_map files) so results
never depend on a price_map.json that happens to sit next to the module.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend" / "orca"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import genai_spans  # noqa: E402
import hubu_span_report  # noqa: E402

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


class TestPriceMap(SpanTestCase):
    def write_map(self, content: str) -> Path:
        p = Path(self.tmp.name) / "price_map.json"
        p.write_text(content, encoding="utf-8")
        return p

    def test_missing_and_explicit_none_mean_no_pricing(self) -> None:
        self.assertEqual(genai_spans.load_price_map(Path(self.tmp.name) / "absent.json"), {})
        self.assertEqual(genai_spans.load_price_map(None), {})
        self.assertEqual(genai_spans.load_price_map(""), {})

    def test_valid_file_loads(self) -> None:
        p = self.write_map(json.dumps({"models": PRICE_MAP}))
        self.assertEqual(genai_spans.load_price_map(p), PRICE_MAP)

    def test_corrupt_price_map_raises_price_map_error(self) -> None:
        corrupt = [
            "not json {",
            json.dumps(["a", "list"]),
            json.dumps({"no_models": {}}),
            json.dumps({"models": ["not", "a", "dict"]}),
            json.dumps({"models": {"m": "not-a-dict"}}),
            json.dumps({"models": {"m": {"inputPer1M": -1}}}),
            json.dumps({"models": {"m": {"inputPer1M": "3.0"}}}),
            json.dumps({"models": {"m": {"inputPer1M": True}}}),
            '{"models": {"m": {"inputPer1M": NaN}}}',
            '{"models": {"m": {"inputPer1M": Infinity}}}',
        ]
        for content in corrupt:
            with self.subTest(content=content):
                p = self.write_map(content)
                with self.assertRaises(genai_spans.PriceMapError):
                    genai_spans.load_price_map(p)
        # A directory where a file is expected is also a diagnosable error.
        with self.assertRaises(genai_spans.PriceMapError):
            genai_spans.load_price_map(Path(self.tmp.name))

    def test_corrupt_default_price_map_fails_record_without_writing(self) -> None:
        p = self.write_map("corrupt {")
        with mock.patch.object(genai_spans, "DEFAULT_PRICE_MAP_PATH", p):
            with self.assertRaises(genai_spans.PriceMapError):
                genai_spans.record_span(
                    self.conn, seat="hubu", model="claude-sonnet-5", input_tokens=10)
            # Explicit pricing bypasses the corrupt default file entirely.
            _, inserted = genai_spans.record_span(
                self.conn, seat="hubu", model="claude-sonnet-5",
                input_tokens=10, price_map={})
            self.assertTrue(inserted)
        self.assertEqual(self.count(), 1)

    def test_estimate_cost_validation(self) -> None:
        est, source = genai_spans.estimate_cost_usd(
            "claude-sonnet-5", input_tokens=1_000_000, price_map=PRICE_MAP)
        self.assertEqual((est, source), (3.0, "price_map_estimate"))
        self.assertEqual(
            genai_spans.estimate_cost_usd("unknown", input_tokens=5, price_map=PRICE_MAP),
            (None, "unpriced"),
        )
        for kwargs in ({"input_tokens": -1}, {"input_tokens": 1.5},
                       {"output_tokens": "5"}, {"cache_read_tokens": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                genai_spans.estimate_cost_usd("claude-sonnet-5", price_map=PRICE_MAP, **kwargs)
        with self.assertRaises(genai_spans.PriceMapError):
            genai_spans.estimate_cost_usd(
                "m", input_tokens=1, price_map={"m": {"inputPer1M": -2}})
        # Huge-int rate: float() overflows; must be PriceMapError, not OverflowError.
        for rate_key in ("inputPer1M", "cacheReadPer1M", "cacheWritePer1M", "outputPer1M"):
            with self.subTest(rate_key=rate_key), \
                    self.assertRaises(genai_spans.PriceMapError):
                genai_spans.estimate_cost_usd(
                    "m", input_tokens=1, price_map={"m": {rate_key: 10**400}})
            with self.subTest(rate_key=rate_key, via="record_span"), \
                    self.assertRaises(genai_spans.PriceMapError):
                genai_spans.record_span(
                    self.conn, seat="hubu", model="m", input_tokens=1,
                    price_map={"m": {rate_key: -(10**400)}})
        with self.assertRaises(ValueError):
            genai_spans.estimate_cost_usd(123, price_map={})  # type: ignore[arg-type]


class TestLedgerImport(SpanTestCase):
    def write_ledger(self, lines: list[str]) -> Path:
        ledger = Path(self.tmp.name) / "cost-ledger.jsonl"
        ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return ledger

    def test_import_skips_observations_and_is_idempotent(self) -> None:
        ledger = self.write_ledger([
            json.dumps({"id": "r1", "kind": "delta", "seat": "gongbu-1",
                        "model": "claude-sonnet-5",
                        "tokens": {"input": 1000, "cacheRead": 9000, "output": 500},
                        "ts": "2026-12-20T00:00:00Z"}),
            json.dumps({"id": "r2", "kind": "observation", "seat": "gongbu-1",
                        "model": "claude-sonnet-5", "tokens": {"input": 999999}}),
            "not-valid-json",
        ])
        s1 = genai_spans.import_from_cost_ledger(self.conn, ledger, price_map=PRICE_MAP)
        self.assertEqual(s1, {"imported": 1, "skipped_duplicate": 0,
                              "skipped_non_delta": 1, "malformed": 1, "rejected": 0})
        s2 = genai_spans.import_from_cost_ledger(self.conn, ledger, price_map=PRICE_MAP)
        self.assertEqual(s2, {"imported": 0, "skipped_duplicate": 1,
                              "skipped_non_delta": 1, "malformed": 1, "rejected": 0})
        r = self.row("ledger-r1")
        self.assertEqual(r["cost_source"], "price_map_estimate")
        self.assertIsNotNone(r["estimated_cost_usd"])

    def test_import_rejects_invalid_rows_without_aborting_or_zeroing(self) -> None:
        def delta(**over):
            base = {"id": "x", "kind": "delta", "seat": "gongbu-1",
                    "model": "claude-sonnet-5", "tokens": {"input": 100, "output": 10},
                    "ts": "2026-12-20T00:00:00Z"}
            base.update(over)
            return json.dumps(base)

        bad_rows = [
            delta(id="neg", tokens={"input": -5}),
            delta(id="float", tokens={"input": 1.5}),
            delta(id="float-int", tokens={"input": 100.0}),
            delta(id="str-tok", tokens={"input": "100"}),
            delta(id="bool-tok", tokens={"input": True}),
            delta(id="null-tok", tokens={"input": None}),
            delta(id="tok-not-dict", tokens=[100]),
            delta(id="tok-missing", tokens=None),
            delta(id="neg-lat", latencyMs=-1),
            delta(id="float-lat", latencyMs=1.5),
            delta(id="str-lat", latencyMs="10"),
            delta(id="seat-int", seat=123),
            delta(id="seat-empty", seat="  "),
            delta(id="model-int", model=123),
            delta(id="provider-dict", provider={"x": 1}),
            delta(id="ts-bad", ts="yesterday-ish"),
            delta(id="ts-int", ts=1234567890),
            delta(id={"nested": 1}),
            json.dumps({"id": "no-seat", "kind": "delta", "tokens": {"input": 1}}),
            json.dumps({"id": "no-tokens", "kind": "delta", "seat": "gongbu-1"}),
        ]
        lines = (
            [delta(id="good-1")]
            + bad_rows
            + ["not json", json.dumps([1, 2]), json.dumps("a string"), ""]
            + [delta(id="good-2")]  # valid row after the bad ones still imports
        )
        ledger = self.write_ledger(lines)
        stats = genai_spans.import_from_cost_ledger(self.conn, ledger, price_map=PRICE_MAP)
        self.assertEqual(stats["imported"], 2)
        self.assertEqual(stats["rejected"], len(bad_rows))
        self.assertEqual(stats["malformed"], 3)
        self.assertEqual(stats["skipped_duplicate"], 0)
        self.assertEqual(stats["skipped_non_delta"], 0)
        # Only the two good rows exist; nothing was zeroed into the DB.
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.row("ledger-good-1")["input_tokens"], 100)
        self.assertIsNone(self.row("ledger-neg"))

    def test_import_duplicate_conflict_is_rejected_not_hidden(self) -> None:
        ledger = self.write_ledger([
            json.dumps({"id": "r1", "kind": "delta", "seat": "gongbu-1",
                        "model": "claude-sonnet-5", "tokens": {"input": 100}}),
            json.dumps({"id": "r1", "kind": "delta", "seat": "gongbu-1",
                        "model": "claude-sonnet-5", "tokens": {"input": 999}}),
            json.dumps({"id": "r1", "kind": "delta", "seat": "gongbu-1",
                        "model": "claude-sonnet-5", "tokens": {"input": 100}}),
        ])
        stats = genai_spans.import_from_cost_ledger(self.conn, ledger, price_map=PRICE_MAP)
        self.assertEqual(stats, {"imported": 1, "skipped_duplicate": 1,
                                 "skipped_non_delta": 0, "malformed": 0, "rejected": 1})
        self.assertEqual(self.row("ledger-r1")["input_tokens"], 100)

    def test_import_missing_ledger_and_corrupt_price_map_raise(self) -> None:
        with self.assertRaises(FileNotFoundError):
            genai_spans.import_from_cost_ledger(
                self.conn, Path(self.tmp.name) / "absent.jsonl", price_map={})
        ledger = self.write_ledger([
            json.dumps({"id": "r1", "kind": "delta", "seat": "gongbu-1",
                        "tokens": {"input": 1}}),
        ])
        bad_map = Path(self.tmp.name) / "price_map.json"
        bad_map.write_text("corrupt {", encoding="utf-8")
        with self.assertRaises(genai_spans.PriceMapError):
            genai_spans.import_from_cost_ledger(self.conn, ledger, price_map_path=bad_map)
        self.assertEqual(self.count(), 0)  # no partial import
        # Missing price map file is fine: rows import as unpriced.
        stats = genai_spans.import_from_cost_ledger(
            self.conn, ledger, price_map_path=Path(self.tmp.name) / "absent.json")
        self.assertEqual(stats["imported"], 1)
        self.assertEqual(self.row("ledger-r1")["cost_source"], "unpriced")


class TestHubuReport(SpanTestCase):
    def seed(self, seat: str, n: int, **kwargs) -> None:
        for i in range(n):
            genai_spans.record_span(
                self.conn, seat=seat, task_id=f"{seat}-{i}",
                price_map=PRICE_MAP, **kwargs)

    def test_hubu_report_metrics_alerts_and_cli(self) -> None:
        # Seat with low cache hit rate (20%) and high rework (50%)
        for i in range(4):
            genai_spans.record_span(
                self.conn,
                seat="gongbu-2",
                task_id=f"T-{i}",
                model="claude-sonnet-5",
                input_tokens=4000,
                cache_read_tokens=1000,
                output_tokens=500,
                latency_ms=100 * (i + 1),
                outcome="rejected" if i < 2 else "ok",
                price_map=PRICE_MAP,
            )
        rep = hubu_span_report.build_report(self.conn)
        g2 = rep["by_seat"]["gongbu-2"]
        self.assertAlmostEqual(g2["cache_read_hit_rate"], 0.2, places=4)
        self.assertAlmostEqual(g2["rework_rate"], 0.5, places=4)
        self.assertEqual(g2["tasks"], 4)
        self.assertIsNone(g2["actual_cost_usd"])
        alert_kinds = {a["kind"] for a in rep["alerts"]}
        self.assertIn("low_cache_hit_rate", alert_kinds)
        self.assertIn("high_rework_rate", alert_kinds)

        # CLI JSON & --fail-on-alert check
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "hubu_span_report.py"),
             "--db", str(self.db_path), "--json", "--fail-on-alert"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 2)
        parsed = json.loads(proc.stdout)
        self.assertEqual(parsed["overall"]["calls"], 4)

    def test_report_empty_database(self) -> None:
        rep = hubu_span_report.build_report(self.conn)
        self.assertEqual(rep["overall"]["calls"], 0)
        self.assertEqual(rep["overall"]["tasks"], 0)
        self.assertIsNone(rep["overall"]["cache_read_hit_rate"])
        self.assertIsNone(rep["overall"]["rework_rate"])
        self.assertIsNone(rep["overall"]["actual_cost_usd"])
        self.assertEqual(rep["overall"]["estimated_cost_usd"], 0.0)
        self.assertEqual(rep["by_seat"], {})
        self.assertEqual(rep["alerts"], [])
        # Table format also renders an empty DB.
        self.assertIn("TOTAL", hubu_span_report.format_table(rep))

        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "hubu_span_report.py"),
             "--db", str(self.db_path), "--json"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["overall"]["calls"], 0)

    def test_report_rejects_invalid_filters(self) -> None:
        for bad in (-1, -0.5, math.nan, math.inf, True, "24", 10**400, 1e308):
            with self.subTest(since_hours=repr(bad)), self.assertRaises(ValueError):
                hubu_span_report.build_report(self.conn, since_hours=bad)
        for bad_seat in ("", "   ", 123):
            with self.subTest(seat=repr(bad_seat)), self.assertRaises(ValueError):
                hubu_span_report.build_report(self.conn, seat=bad_seat)
        for kwargs in ({"cache_alert_threshold": -0.1},
                       {"cache_alert_threshold": 1.1},
                       {"rework_alert_threshold": math.nan},
                       {"min_prompt_tokens_for_cache_alert": -1},
                       {"min_prompt_tokens_for_cache_alert": 1.5},
                       {"cache_alert_threshold": 10**400},
                       {"rework_alert_threshold": -(10**400)}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                hubu_span_report.build_report(self.conn, **kwargs)
        # since_hours=0 is valid (cutoff = now), as is a seat filter.
        rep = hubu_span_report.build_report(self.conn, since_hours=0, seat="nobody")
        self.assertIsNotNone(rep["since_utc"])
        self.assertEqual(rep["overall"]["calls"], 0)

        # CLI: negative --since-hours is a diagnosable failure, exit 3.
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "hubu_span_report.py"),
             "--db", str(self.db_path), "--json", "--since-hours", "-1"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(json.loads(proc.stderr)["error"], "ValueError")

        # CLI: argparse parse failures (non-numeric --since-hours, unknown
        # flag, missing value) are also exit 3 with structured JSON on
        # stderr -- not argparse's default usage text + exit 2.
        for extra in (["--since-hours", "abc"], ["--since-hours"],
                      ["--no-such-flag"], ["--since-hours", "1e308"]):
            with self.subTest(extra=extra):
                proc = subprocess.run(
                    [sys.executable, str(REPO_ROOT / "scripts" / "hubu_span_report.py"),
                     "--db", str(self.db_path), "--json", *extra],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 3)
                self.assertEqual(proc.stdout, "")
                err = json.loads(proc.stderr)
                self.assertIn(err["error"], ("ArgumentError", "ValueError"))
                self.assertTrue(err["message"])

        # CLI: missing --import-ledger file is exit 3, not an empty success.
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "hubu_span_report.py"),
             "--db", str(self.db_path), "--json",
             "--import-ledger", str(Path(self.tmp.name) / "absent.jsonl")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(json.loads(proc.stderr)["error"], "FileNotFoundError")

    def test_cli_parse_failure_exit3_structured_json(self) -> None:
        # Non-numeric --since-hours fails inside argparse; contract is
        # exit 3 + structured JSON on stderr, not argparse exit 2 + usage.
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "hubu_span_report.py"),
             "--db", str(self.db_path), "--json", "--since-hours", "abc"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(proc.stdout, "")
        err = json.loads(proc.stderr)
        self.assertEqual(err["error"], "ArgumentError")
        self.assertIn("--since-hours", err["message"])
        # --help is not an error: still exit 0 with usage on stdout.
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "hubu_span_report.py"),
             "--help"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--since-hours", proc.stdout)

    def test_report_threshold_boundaries(self) -> None:
        # Cache hit exactly at threshold (0.50) with prompt exactly at the
        # minimum: eligible by volume, but hit == threshold is not below it.
        self.seed("edge-cache", 1, model="claude-sonnet-5",
                  input_tokens=5000, cache_read_tokens=5000, output_tokens=10)
        # Just below threshold at exactly the minimum prompt volume.
        self.seed("below-cache", 1, model="claude-sonnet-5",
                  input_tokens=5001, cache_read_tokens=4999, output_tokens=10)
        # Rework exactly at threshold (1/4 = 0.25): not above, no alert.
        for i in range(4):
            genai_spans.record_span(
                self.conn, seat="edge-rework", task_id=f"er-{i}",
                model="claude-sonnet-5", input_tokens=100, cache_read_tokens=10000,
                outcome="rejected" if i == 0 else "ok", price_map=PRICE_MAP)
        # Rework above threshold (2/4 = 0.50): alert.
        for i in range(4):
            genai_spans.record_span(
                self.conn, seat="above-rework", task_id=f"ar-{i}",
                model="claude-sonnet-5", input_tokens=100, cache_read_tokens=10000,
                outcome="rejected" if i < 2 else "ok", price_map=PRICE_MAP)

        rep = hubu_span_report.build_report(self.conn)
        alerts = {(a["seat"], a["kind"]) for a in rep["alerts"]}
        self.assertNotIn(("edge-cache", "low_cache_hit_rate"), alerts)
        self.assertIn(("below-cache", "low_cache_hit_rate"), alerts)
        self.assertNotIn(("edge-rework", "high_rework_rate"), alerts)
        self.assertIn(("above-rework", "high_rework_rate"), alerts)
        self.assertAlmostEqual(
            rep["by_seat"]["edge-cache"]["cache_read_hit_rate"], 0.5, places=4)
        self.assertAlmostEqual(
            rep["by_seat"]["edge-rework"]["rework_rate"], 0.25, places=4)

    def test_report_mixed_cost_sources_stay_separated(self) -> None:
        genai_spans.record_span(  # estimate only
            self.conn, seat="mix", task_id="m1", model="claude-sonnet-5",
            input_tokens=100_000, output_tokens=0, price_map=PRICE_MAP)  # est 0.30
        genai_spans.record_span(  # actual billed (estimate kept for comparison)
            self.conn, seat="mix", task_id="m2", model="claude-sonnet-5",
            input_tokens=100_000, output_tokens=0, actual_cost_usd=0.42,
            price_map=PRICE_MAP)
        genai_spans.record_span(  # unpriced
            self.conn, seat="mix", task_id="m3", model="unknown-model",
            input_tokens=100_000, price_map=PRICE_MAP)
        rep = hubu_span_report.build_report(self.conn)
        mix = rep["by_seat"]["mix"]
        self.assertEqual(mix["calls"], 3)
        self.assertAlmostEqual(mix["estimated_cost_usd"], 0.60, places=6)
        self.assertAlmostEqual(mix["actual_cost_usd"], 0.42, places=6)
        self.assertEqual(mix["unpriced_spans"], 1)
        self.assertIn(("mix", "unpriced_models_present"),
                      {(a["seat"], a["kind"]) for a in rep["alerts"]})
        # Seat filter isolates the same numbers (surrounding space tolerated,
        # matching the stripped form stored by record_span).
        rep2 = hubu_span_report.build_report(self.conn, seat=" mix ")
        self.assertEqual(rep2["overall"]["calls"], 3)
        self.assertEqual(list(rep2["by_seat"]), ["mix"])


if __name__ == "__main__":
    unittest.main()
