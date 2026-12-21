#!/usr/bin/env python3
"""Hubu per-seat span & cost efficiency report (Wave 1 / Step 1).

Reads backend/orca/genai-spans.sqlite3 and prints per-seat cache_read hit rate,
rework/rejection rate, P50/P95 latency, estimated vs actual cost (strictly separated),
and per-task average cost — zero external dependencies, <1s execution.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend" / "orca"))
import genai_spans  # noqa: E402


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    s = sorted(values)
    k = max(0, min(len(s) - 1, math.ceil(len(s) * pct) - 1))
    return int(s[k])


def _safe_ratio(num: float, den: float) -> float | None:
    return round(num / den, 4) if den > 0 else None


def _validate_threshold(name: str, val: Any) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a finite number in [0, 1], got {val!r}")
    try:
        fval = float(val)
    except OverflowError:  # huge int: documented ValueError, not OverflowError
        raise ValueError(
            f"{name} must be a finite number in [0, 1], "
            "got an integer too large to represent as a float"
        ) from None
    if not math.isfinite(fval) or not 0.0 <= fval <= 1.0:
        raise ValueError(f"{name} must be a finite number in [0, 1], got {val!r}")
    return fval


def build_report(
    conn: sqlite3.Connection,
    *,
    since_hours: float | None = None,
    seat: str | None = None,
    cache_alert_threshold: float = 0.50,
    rework_alert_threshold: float = 0.25,
    min_prompt_tokens_for_cache_alert: int = 10_000,
) -> dict[str, Any]:
    """Build the report. Invalid filters raise ValueError (never a fake-empty
    success): since_hours must be finite and >= 0, seat a non-empty string or
    None, thresholds finite numbers in [0, 1]. An empty database is a valid
    report with zero calls, null rates and no alerts."""
    if since_hours is not None:
        if isinstance(since_hours, bool) or not isinstance(since_hours, (int, float)):
            raise ValueError(f"since_hours must be a finite number >= 0 or None, got {since_hours!r}")
        try:
            since_hours = float(since_hours)
        except OverflowError:  # huge int: documented ValueError
            raise ValueError(
                "since_hours must be a finite number >= 0 or None, "
                "got an integer too large to represent as a float"
            ) from None
        if not math.isfinite(since_hours) or since_hours < 0:
            raise ValueError(f"since_hours must be a finite number >= 0 or None, got {since_hours!r}")
    if seat is not None and (not isinstance(seat, str) or not seat.strip()):
        raise ValueError(f"seat must be a non-empty string or None, got {seat!r}")
    if seat is not None:
        seat = seat.strip()  # stored seats are stripped; match that form
    cache_alert_threshold = _validate_threshold("cache_alert_threshold", cache_alert_threshold)
    rework_alert_threshold = _validate_threshold("rework_alert_threshold", rework_alert_threshold)
    if (
        isinstance(min_prompt_tokens_for_cache_alert, bool)
        or not isinstance(min_prompt_tokens_for_cache_alert, int)
        or min_prompt_tokens_for_cache_alert < 0
    ):
        raise ValueError(
            "min_prompt_tokens_for_cache_alert must be a non-negative integer, "
            f"got {min_prompt_tokens_for_cache_alert!r}"
        )
    clauses: list[str] = []
    params: list[Any] = []
    cutoff_iso: str | None = None
    if since_hours is not None:
        try:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=since_hours)
        except OverflowError:  # finite but absurd, e.g. --since-hours 1e308
            raise ValueError(
                f"since_hours is too large to represent as a cutoff time, got {since_hours!r}"
            ) from None
        cutoff_iso = cutoff.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        clauses.append("created_at_utc >= ?")
        params.append(cutoff_iso)
    if seat:
        clauses.append("seat = ?")
        params.append(seat)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT * FROM spans {where} ORDER BY created_at_utc ASC", params).fetchall()

    by_seat: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for r in rows:
        by_seat[r["seat"]].append(r)

    def summarize(group: list[sqlite3.Row]) -> dict[str, Any]:
        calls = len(group)
        in_tok = sum(int(r["input_tokens"]) for r in group)
        cr_tok = sum(int(r["cache_read_tokens"]) for r in group)
        cw_tok = sum(int(r["cache_write_tokens"]) for r in group)
        out_tok = sum(int(r["output_tokens"]) for r in group)
        prompt_total = in_tok + cr_tok + cw_tok

        rework_count = sum(
            1 for r in group if r["outcome"] == "rejected" or (r["rework_of_span_id"] or "") != ""
        )
        error_count = sum(1 for r in group if r["outcome"] in ("error", "timeout"))
        lats = [int(r["latency_ms"]) for r in group]

        est_vals = [float(r["estimated_cost_usd"]) for r in group if r["estimated_cost_usd"] is not None]
        act_vals = [float(r["actual_cost_usd"]) for r in group if r["actual_cost_usd"] is not None]
        unpriced = sum(1 for r in group if r["cost_source"] == "unpriced")

        tasks = {r["task_id"] for r in group if r["task_id"]}
        est_sum = round(sum(est_vals), 6) if est_vals else 0.0
        act_sum = round(sum(act_vals), 6) if act_vals else None

        return {
            "calls": calls,
            "tasks": len(tasks),
            "input_tokens": in_tok,
            "cache_read_tokens": cr_tok,
            "cache_write_tokens": cw_tok,
            "output_tokens": out_tok,
            "prompt_tokens_total": prompt_total,
            "cache_read_hit_rate": _safe_ratio(cr_tok, prompt_total),
            "rework_count": rework_count,
            "rework_rate": _safe_ratio(rework_count, calls),
            "error_count": error_count,
            "p50_latency_ms": _percentile(lats, 0.50),
            "p95_latency_ms": _percentile(lats, 0.95),
            "estimated_cost_usd": est_sum,
            "actual_cost_usd": act_sum,
            "unpriced_spans": unpriced,
            "avg_estimated_cost_per_task_usd": round(est_sum / len(tasks), 6) if tasks else None,
        }

    seat_summaries: dict[str, dict[str, Any]] = {}
    alerts: list[dict[str, Any]] = []
    for s_name in sorted(by_seat.keys()):
        s_data = summarize(by_seat[s_name])
        seat_summaries[s_name] = s_data
        hit = s_data["cache_read_hit_rate"]
        if (
            hit is not None
            and s_data["prompt_tokens_total"] >= min_prompt_tokens_for_cache_alert
            and hit < cache_alert_threshold
        ):
            alerts.append({
                "seat": s_name,
                "kind": "low_cache_hit_rate",
                "value": hit,
                "threshold": cache_alert_threshold,
            })
        rw = s_data["rework_rate"]
        if rw is not None and s_data["calls"] >= 4 and rw > rework_alert_threshold:
            alerts.append({
                "seat": s_name,
                "kind": "high_rework_rate",
                "value": rw,
                "threshold": rework_alert_threshold,
            })
        if s_data["unpriced_spans"] > 0:
            alerts.append({
                "seat": s_name,
                "kind": "unpriced_models_present",
                "unpriced_spans": s_data["unpriced_spans"],
            })

    return {
        "schema": "hubu-span-report/v1",
        "generated_at_utc": genai_spans.utc_now_iso(),
        "since_utc": cutoff_iso,
        "cost_accounting_note": "estimated_cost_usd is price_map estimate only; actual_cost_usd stays null unless real billed cost is recorded.",
        "overall": summarize(rows),
        "by_seat": seat_summaries,
        "alerts": alerts,
    }


def format_table(report: dict[str, Any]) -> str:
    lines = [
        f"Hubu GenAI Span Report ({report['generated_at_utc']})",
        f"Note: {report['cost_accounting_note']}",
        "",
        f"{'SEAT':<14} {'CALLS':>6} {'TASKS':>5} {'CACHE_HIT':>9} {'REWORK':>7} {'P95ms':>7} {'EST_USD':>10} {'ACT_USD':>10} {'UNPRICED':>8}",
        "-" * 86,
    ]
    for seat, d in report["by_seat"].items():
        hit = f"{d['cache_read_hit_rate']*100:.1f}%" if d["cache_read_hit_rate"] is not None else "N/A"
        rw = f"{d['rework_rate']*100:.1f}%" if d["rework_rate"] is not None else "N/A"
        act = f"${d['actual_cost_usd']:.4f}" if d["actual_cost_usd"] is not None else "null"
        lines.append(
            f"{seat:<14} {d['calls']:>6} {d['tasks']:>5} {hit:>9} {rw:>7} {d['p95_latency_ms']:>7} "
            f"${d['estimated_cost_usd']:>9.4f} {act:>10} {d['unpriced_spans']:>8}"
        )
    ov = report["overall"]
    hit = f"{ov['cache_read_hit_rate']*100:.1f}%" if ov["cache_read_hit_rate"] is not None else "N/A"
    rw = f"{ov['rework_rate']*100:.1f}%" if ov["rework_rate"] is not None else "N/A"
    act = f"${ov['actual_cost_usd']:.4f}" if ov["actual_cost_usd"] is not None else "null"
    lines.append("-" * 86)
    lines.append(
        f"{'TOTAL':<14} {ov['calls']:>6} {ov['tasks']:>5} {hit:>9} {rw:>7} {ov['p95_latency_ms']:>7} "
        f"${ov['estimated_cost_usd']:>9.4f} {act:>10} {ov['unpriced_spans']:>8}"
    )
    if report["alerts"]:
        lines.append("")
        lines.append("Alerts:")
        for a in report["alerts"]:
            lines.append(f"  - [{a['seat']}] {a['kind']}: {json.dumps(a, ensure_ascii=False)}")
    return "\n".join(lines)


class _CliArgumentError(Exception):
    """argparse rejected the command line (bad value, unknown flag, ...)."""


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # Default argparse prints usage and exits 2; the CLI contract here
        # is exit 3 with a structured JSON error on stderr (see main), so
        # raise instead and let main format it. --help still exits 0 via
        # argparse's normal SystemExit path.
        raise _CliArgumentError(message)


def main(argv: list[str] | None = None) -> int:
    # Exit codes: 0 ok, 2 alerts with --fail-on-alert, 3 diagnosable failure
    # (bad arguments -- including argparse parse failures such as a
    # non-numeric --since-hours -- missing/corrupt ledger or price map,
    # database error). Failures print a structured error to stderr; nothing
    # is reported as a successful empty report. Note --import-ledger writes
    # first, then reports; per-row rejects are counted in
    # report["backfill"], while a systemic import failure exits 3 before
    # any report is printed.
    ap = _ArgumentParser(description="Hubu per-seat GenAI span & cost efficiency report")
    ap.add_argument("--db", default=str(genai_spans.DEFAULT_DB_PATH), help="Path to genai-spans.sqlite3")
    ap.add_argument("--since-hours", type=float, default=None, help="Only include spans within last N hours")
    ap.add_argument("--seat", default=None, help="Filter to a single seat")
    ap.add_argument("--import-ledger", default=None, help="Backfill delta rows from cost-ledger.jsonl before reporting")
    ap.add_argument("--json", action="store_true", help="Output JSON instead of table")
    ap.add_argument("--fail-on-alert", action="store_true", help="Exit 2 if any alert triggers")
    try:
        args = ap.parse_args(argv)
    except _CliArgumentError as exc:
        print(
            json.dumps(
                {"error": "ArgumentError", "message": str(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 3
    try:
        conn = genai_spans.open_db(args.db)
        try:
            backfill = None
            if args.import_ledger:
                backfill = genai_spans.import_from_cost_ledger(conn, args.import_ledger)
            report = build_report(conn, since_hours=args.since_hours, seat=args.seat)
            if backfill is not None:
                report["backfill"] = backfill
        finally:
            conn.close()
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(
            json.dumps(
                {"error": type(exc).__name__, "message": str(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 3

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_table(report))
    return 2 if (args.fail_on_alert and report["alerts"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
