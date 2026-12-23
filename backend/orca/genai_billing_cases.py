"""Price-map validation and ledger backfill cases for test_genai_spans."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest import mock

from genai_span_fixture import PRICE_MAP, SpanTestCase
import genai_spans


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

    def test_snapshot_rollover_preserves_line_numbers_and_invalid_utf8(self) -> None:
        ledger = Path(self.tmp.name) / "large.jsonl"
        row = b'{"kind":"delta","seat":"a\xff","tokens":{}}'
        with ledger.open("wb") as stream:
            stream.write(row + b"\r\n")
            # More than 1 MiB, including mixed line endings and blank lines.
            for _ in range(1025):
                stream.write(b" " * 1024 + b"\r")
            stream.write("bad\u2028\n".encode() + row)
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("whole file read")):
            stats = genai_spans.import_from_cost_ledger(self.conn, ledger, price_map={})
        self.assertEqual(stats, {"imported": 2, "skipped_duplicate": 0,
                                 "skipped_non_delta": 0, "malformed": 1, "rejected": 0})
        text = row.decode("utf-8", errors="replace")
        for number in (1, 1029):
            digest = hashlib.sha256(f"{number}|{text}".encode()).hexdigest()[:16]
            self.assertEqual(self.row(f"ledger-{digest}")["seat"], "a\ufffd")
        replay = genai_spans.import_from_cost_ledger(self.conn, ledger, price_map={})
        self.assertEqual(replay["skipped_duplicate"], 2)
        self.assertEqual(self.count(), 2)

    def test_ledger_read_failure_before_eof_does_not_commit_prefix(self) -> None:
        ledger = self.write_ledger([])
        source = mock.MagicMock()
        source.read.side_effect = [
            '{"id":"first","kind":"delta","seat":"a","tokens":{}}\n',
            OSError("read interrupted"),
        ]
        with mock.patch.object(Path, "open") as opened:
            opened.return_value.__enter__.return_value = source
            with self.assertRaisesRegex(OSError, "read interrupted"):
                genai_spans.import_from_cost_ledger(self.conn, ledger, price_map={})
        self.assertEqual(self.count(), 0)
