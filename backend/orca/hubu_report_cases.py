"""Hubu report totals, thresholds and CLI cases for test_genai_spans."""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

from genai_span_fixture import PRICE_MAP, REPO_ROOT, SpanTestCase
import genai_spans
import hubu_span_report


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
