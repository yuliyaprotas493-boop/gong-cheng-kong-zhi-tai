#!/usr/bin/env python3
"""OTel GenAI + MCP minimal SQLite span ledger (Wave 1 / Step 1).

Zero-dependency single-host observability store:
- SQLite WAL + busy_timeout + explicit BEGIN IMMEDIATE (avoids sqlite3 autocommit races).
- Strict Hubu accounting isolation: estimated_cost_usd (from price_map.json) and
  actual_cost_usd (real billed only) are never conflated; unpriced models stay NULL.
- Idempotent span_id writes + backfill bridge from existing cost-ledger.jsonl.

Validation policy (fail-closed, no silent repair):
- Public write APIs validate types/ranges and raise ValueError on bad input;
  nothing is coerced (no int("12"), no max(0, -5), no str(123) for text fields).
- Cost fields must agree with cost_source (see _resolve_costs for the table).
- A missing price_map.json means "no prices known" ({} -> unpriced); a present
  but corrupt/unreadable price map raises PriceMapError so a config error is
  never silently reported as "model unpriced".
- Ledger backfill validates row by row: bad JSON / non-object rows count as
  ``malformed``, parseable delta rows with invalid fields (or a duplicate id
  whose content conflicts with the stored row) count as ``rejected``; neither
  aborts the batch nor is silently zeroed. Systemic failures (missing ledger
  file, corrupt price map, database errors) raise before/without partial
  silent success so the caller can diagnose them.
"""
from __future__ import annotations

import contextlib
import json
import math
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

if __package__:
    from .genai_span_db import DEFAULT_DB_PATH, HERE, SCHEMA_SQL, open_db
    from .genai_span_values import (
        PriceMapError, VALID_COST_SOURCES, VALID_OUTCOMES, _resolve_costs,
        _validate_enum, _validate_meta, _validate_non_neg_int, _validate_optional_id,
        _validate_price_map, _validate_text, _validate_timestamp,
    )
else:
    from genai_span_db import DEFAULT_DB_PATH, HERE, SCHEMA_SQL, open_db
    from genai_span_values import (
        PriceMapError, VALID_COST_SOURCES, VALID_OUTCOMES, _resolve_costs,
        _validate_enum, _validate_meta, _validate_non_neg_int, _validate_optional_id,
        _validate_price_map, _validate_text, _validate_timestamp,
    )

DEFAULT_PRICE_MAP_PATH = HERE / "price_map.json"

# Sentinel distinguishing "caller did not specify a path" (use the default
# price_map.json next to this module) from an explicit None/"" (no pricing).
_USE_DEFAULT_PRICE_MAP = object()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# --------------------------------------------------------------------------
# Price map
# --------------------------------------------------------------------------

def load_price_map(
    price_map_path: str | Path | None | object = _USE_DEFAULT_PRICE_MAP,
) -> dict[str, dict[str, float]]:
    """Load price_map.json.

    - No argument: the default file next to this module.
    - Explicit None/"": no pricing ({}), models report as unpriced.
    - File missing: {} (no prices known yet -- not an error).
    - File present but unreadable, invalid JSON, wrong shape, or containing
      invalid rates: raise PriceMapError naming the path and the reason.
    """
    if price_map_path is _USE_DEFAULT_PRICE_MAP:
        price_map_path = DEFAULT_PRICE_MAP_PATH
    if not price_map_path:
        return {}
    if not isinstance(price_map_path, (str, Path)):
        raise PriceMapError(f"price map path must be a string or Path, got {price_map_path!r}")
    p = Path(price_map_path)
    if not p.exists():
        return {}
    try:
        raw_text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise PriceMapError(f"cannot read price map {p}: {exc}") from None
    except UnicodeDecodeError as exc:
        raise PriceMapError(f"price map {p} is not valid UTF-8: {exc}") from None
    try:
        raw = json.loads(raw_text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise PriceMapError(f"price map {p} is not valid JSON: {exc}") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("models"), dict):
        raise PriceMapError(
            f"price map {p} must be a JSON object with a 'models' object"
        )
    return _validate_price_map(raw["models"], origin=str(p))


def estimate_cost_usd(
    model: str,
    *,
    input_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    output_tokens: int = 0,
    price_map: dict[str, dict[str, float]] | None = None,
) -> tuple[float | None, str]:
    """Compute price-map estimate without ever pretending to be actual billed cost.

    price_map=None loads the default file (PriceMapError if corrupt);
    price_map={} means no pricing. Invalid token counts raise ValueError,
    invalid rates raise PriceMapError.
    """
    _validate_text("model", model)
    in_tok = _validate_non_neg_int("input_tokens", input_tokens)
    cr_tok = _validate_non_neg_int("cache_read_tokens", cache_read_tokens)
    cw_tok = _validate_non_neg_int("cache_write_tokens", cache_write_tokens)
    out_tok = _validate_non_neg_int("output_tokens", output_tokens)
    pm = load_price_map() if price_map is None else _validate_price_map(price_map, origin="argument")
    rates = pm.get(model)
    if rates is None:
        return None, "unpriced"
    in_r = float(rates.get("inputPer1M", 0.0))
    cr_r = float(rates.get("cacheReadPer1M", in_r))
    cw_r = float(rates.get("cacheWritePer1M", in_r))
    out_r = float(rates.get("outputPer1M", 0.0))
    total = (
        in_tok * in_r + cr_tok * cr_r + cw_tok * cw_r + out_tok * out_r
    ) / 1_000_000.0
    if not math.isfinite(total):  # overflow from absurd token counts/rates
        raise ValueError("estimated cost overflowed to a non-finite value")
    return round(total, 8), "price_map_estimate"


# --------------------------------------------------------------------------
# Writing spans
# --------------------------------------------------------------------------

def record_span(
    conn: sqlite3.Connection,
    *,
    seat: str,
    model: str = "",
    task_id: str = "",
    operation: str = "chat",
    provider: str = "",
    input_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    output_tokens: int = 0,
    reasoning_tokens: int = 0,
    latency_ms: int = 0,
    outcome: str = "ok",
    span_id: str | None = None,
    trace_id: str | None = None,
    parent_span_id: str | None = None,
    rework_of_span_id: str | None = None,
    error_code: str = "",
    actual_cost_usd: float | None = None,
    estimated_cost_usd: float | None = None,
    cost_source: str | None = None,
    meta: dict[str, Any] | None = None,
    created_at_utc: str | None = None,
    price_map: dict[str, dict[str, float]] | None = None,
) -> tuple[str, bool]:
    """Insert one span idempotently under BEGIN IMMEDIATE. Returns (span_id, inserted).

    All inputs are validated before any write; invalid input raises ValueError
    (PriceMapError, a ValueError subclass, for a corrupt price map) and writes
    nothing. A duplicate span_id is first-wins: (span_id, False), stored row
    unchanged. price_map=None loads the default price_map.json; pass {} to
    disable pricing explicitly.
    """
    seat_v = _validate_text("seat", seat, allow_empty=False).strip()
    model_v = _validate_text("model", model)
    task_v = _validate_text("task_id", task_id)
    operation_v = _validate_text("operation", operation, allow_empty=False)
    provider_v = _validate_text("provider", provider)
    error_v = _validate_text("error_code", error_code)
    outcome_v = _validate_enum("outcome", outcome, VALID_OUTCOMES)
    in_tok = _validate_non_neg_int("input_tokens", input_tokens)
    cr_tok = _validate_non_neg_int("cache_read_tokens", cache_read_tokens)
    cw_tok = _validate_non_neg_int("cache_write_tokens", cache_write_tokens)
    out_tok = _validate_non_neg_int("output_tokens", output_tokens)
    rs_tok = _validate_non_neg_int("reasoning_tokens", reasoning_tokens)
    lat = _validate_non_neg_int("latency_ms", latency_ms)
    sid = _validate_optional_id("span_id", span_id) or uuid.uuid4().hex[:16]
    tid = _validate_optional_id("trace_id", trace_id) or sid
    parent_v = _validate_optional_id("parent_span_id", parent_span_id)
    rework_v = _validate_optional_id("rework_of_span_id", rework_of_span_id)
    ts = utc_now_iso() if created_at_utc is None else _validate_timestamp("created_at_utc", created_at_utc)
    meta_str = _validate_meta(meta)
    est_cost, act_cost, resolved_source = _resolve_costs(
        estimate_cost_usd=estimate_cost_usd,
        model=model_v,
        in_tok=in_tok,
        cr_tok=cr_tok,
        cw_tok=cw_tok,
        out_tok=out_tok,
        estimated_cost_usd=estimated_cost_usd,
        actual_cost_usd=actual_cost_usd,
        cost_source=cost_source,
        price_map=price_map,
    )

    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO spans (
                span_id, trace_id, parent_span_id, task_id, seat, operation,
                provider, model, input_tokens, cache_read_tokens, cache_write_tokens,
                output_tokens, reasoning_tokens, estimated_cost_usd, actual_cost_usd,
                cost_source, latency_ms, outcome, rework_of_span_id, error_code,
                meta_json, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid, tid, parent_v, task_v, seat_v, operation_v,
                provider_v, model_v, in_tok, cr_tok, cw_tok,
                out_tok, rs_tok, est_cost, act_cost,
                resolved_source, lat, outcome_v, rework_v, error_v,
                meta_str, ts,
            ),
        )
        inserted = cur.rowcount == 1
        conn.execute("COMMIT")
        return sid, inserted
    except Exception:
        with contextlib.suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise


@contextlib.contextmanager
def trace_span(
    conn: sqlite3.Connection,
    *,
    seat: str,
    model: str = "",
    task_id: str = "",
    operation: str = "chat",
    provider: str = "",
    trace_id: str | None = None,
    parent_span_id: str | None = None,
    rework_of_span_id: str | None = None,
    price_map: dict[str, dict[str, float]] | None = None,
) -> Iterator[dict[str, Any]]:
    """Context manager for 1-line instrumentation around any LLM/tool call.

    Static arguments are validated before the body runs (fail fast, no wasted
    business call). Values the body puts in ctx are passed to record_span
    uncoerced and validated there -- a float/string/bool token count is an
    error, not silently int()-converted.

    Failure policy: if the body raised, the original exception always wins;
    a recording failure is attached to it as a note instead of masking it.
    If the body succeeded but recording fails, the recording error propagates
    so telemetry loss is visible to the caller.
    """
    # Fail fast on static args before running the instrumented call.
    _validate_text("seat", seat, allow_empty=False)
    _validate_text("model", model)
    _validate_text("task_id", task_id)
    _validate_text("operation", operation, allow_empty=False)
    _validate_text("provider", provider)
    _validate_optional_id("trace_id", trace_id)
    _validate_optional_id("parent_span_id", parent_span_id)
    _validate_optional_id("rework_of_span_id", rework_of_span_id)
    if price_map is not None:
        _validate_price_map(price_map, origin="argument")

    ctx: dict[str, Any] = {
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "actual_cost_usd": None,
        "estimated_cost_usd": None,
        "cost_source": None,
        "outcome": "ok",
        "error_code": "",
        "meta": {},
    }
    t0 = time.monotonic()
    body_exc: BaseException | None = None
    try:
        yield ctx
    except BaseException as exc:  # noqa: BLE001 - re-raised below, outcome recorded
        body_exc = exc
        if ctx.get("outcome") in (None, "ok"):
            ctx["outcome"] = "timeout" if isinstance(exc, TimeoutError) else "error"
        if not ctx.get("error_code"):
            ctx["error_code"] = type(exc).__name__
        raise
    finally:
        elapsed_ms = max(0, int((time.monotonic() - t0) * 1000))
        try:
            record_span(
                conn,
                seat=seat,
                model=model,
                task_id=task_id,
                operation=operation,
                provider=provider,
                input_tokens=ctx.get("input_tokens", 0),
                cache_read_tokens=ctx.get("cache_read_tokens", 0),
                cache_write_tokens=ctx.get("cache_write_tokens", 0),
                output_tokens=ctx.get("output_tokens", 0),
                reasoning_tokens=ctx.get("reasoning_tokens", 0),
                latency_ms=elapsed_ms,
                outcome=ctx.get("outcome", "ok"),
                trace_id=trace_id,
                parent_span_id=parent_span_id,
                rework_of_span_id=rework_of_span_id,
                error_code=ctx.get("error_code", ""),
                actual_cost_usd=ctx.get("actual_cost_usd"),
                estimated_cost_usd=ctx.get("estimated_cost_usd"),
                cost_source=ctx.get("cost_source"),
                meta=ctx.get("meta"),
                price_map=price_map,
            )
        except Exception as rec_exc:  # noqa: BLE001 - policy documented above
            if body_exc is None:
                raise
            body_exc.add_note(f"trace_span recording failed: {rec_exc!r}")


# --------------------------------------------------------------------------
# Ledger backfill
# --------------------------------------------------------------------------

def import_from_cost_ledger(
    conn: sqlite3.Connection,
    ledger_path: str | Path,
    *,
    price_map_path: str | Path | None | object = _USE_DEFAULT_PRICE_MAP,
    price_map: dict[str, dict[str, float]] | None = None,
) -> dict[str, int]:
    """Idempotently backfill delta rows from cost-ledger.jsonl (skips observations).

    Returns counts: imported / skipped_duplicate / skipped_non_delta /
    malformed (unparseable or non-object lines) / rejected (delta rows with
    invalid fields, or a duplicate id whose content conflicts with the stored
    row). Bad rows never abort the batch and are never silently repaired.

    Raises FileNotFoundError if the ledger does not exist and PriceMapError
    if the price map is corrupt -- both before importing anything, so a
    systemic failure cannot look like a successful empty import. An explicit
    price_map dict takes precedence over price_map_path.
    """
    if not isinstance(ledger_path, (str, Path)):
        raise ValueError(f"ledger_path must be a string or Path, got {ledger_path!r}")
    p = Path(ledger_path)
    if not p.exists():
        raise FileNotFoundError(f"cost ledger not found: {p}")
    if price_map is not None:
        pm = _validate_price_map(price_map, origin="argument")
    else:
        pm = load_price_map(price_map_path)
    if __package__:
        from .genai_ledger import backfill_ledger
    else:
        from genai_ledger import backfill_ledger
    return backfill_ledger(conn, p, pm, record_span)
