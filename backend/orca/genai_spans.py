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
import hashlib
import json
import math
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

HERE = Path(__file__).resolve().parent
DEFAULT_DB_PATH = HERE / "genai-spans.sqlite3"
DEFAULT_PRICE_MAP_PATH = HERE / "price_map.json"

VALID_OUTCOMES = frozenset({"ok", "error", "rejected", "timeout"})
VALID_COST_SOURCES = frozenset({"price_map_estimate", "actual_billed", "unpriced"})
_RATE_KEYS = ("inputPer1M", "cacheReadPer1M", "cacheWritePer1M", "outputPer1M")

# Sentinel distinguishing "caller did not specify a path" (use the default
# price_map.json next to this module) from an explicit None/"" (no pricing).
_USE_DEFAULT_PRICE_MAP = object()


class PriceMapError(ValueError):
    """Price map exists but is unreadable/corrupt/invalid.

    Distinct from a *missing* price map (which yields {} / unpriced) so a
    broken config can never masquerade as "model has no price".
    """


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS spans (
    span_id TEXT PRIMARY KEY CHECK (length(trim(span_id)) > 0),
    trace_id TEXT NOT NULL CHECK (length(trim(trace_id)) > 0),
    parent_span_id TEXT,
    task_id TEXT NOT NULL DEFAULT '',
    seat TEXT NOT NULL CHECK (length(trim(seat)) > 0),
    operation TEXT NOT NULL DEFAULT 'chat',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    cache_read_tokens INTEGER NOT NULL DEFAULT 0 CHECK (cache_read_tokens >= 0),
    cache_write_tokens INTEGER NOT NULL DEFAULT 0 CHECK (cache_write_tokens >= 0),
    output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    reasoning_tokens INTEGER NOT NULL DEFAULT 0 CHECK (reasoning_tokens >= 0),
    estimated_cost_usd REAL CHECK (estimated_cost_usd IS NULL OR estimated_cost_usd >= 0),
    actual_cost_usd REAL CHECK (actual_cost_usd IS NULL OR actual_cost_usd >= 0),
    cost_source TEXT NOT NULL DEFAULT 'unpriced'
        CHECK (cost_source IN ('price_map_estimate', 'actual_billed', 'unpriced')),
    latency_ms INTEGER NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    outcome TEXT NOT NULL DEFAULT 'ok'
        CHECK (outcome IN ('ok', 'error', 'rejected', 'timeout')),
    rework_of_span_id TEXT,
    error_code TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_spans_created ON spans (created_at_utc);
CREATE INDEX IF NOT EXISTS idx_spans_seat_created ON spans (seat, created_at_utc);
CREATE INDEX IF NOT EXISTS idx_spans_task ON spans (task_id);
CREATE INDEX IF NOT EXISTS idx_spans_model ON spans (model);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def open_db(db_path: str | Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open SQLite in WAL mode with manual transaction control (isolation_level=None)."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.executescript(SCHEMA_SQL)
    return conn


# --------------------------------------------------------------------------
# Validation helpers (shared by every public write path)
# --------------------------------------------------------------------------

_SQLITE_INT64_MAX = 2**63 - 1


def _validate_non_neg_int(name: str, val: Any) -> int:
    if (
        isinstance(val, bool)
        or not isinstance(val, int)
        or val < 0
        or val > _SQLITE_INT64_MAX
    ):
        raise ValueError(
            f"{name} must be a non-negative integer <= {_SQLITE_INT64_MAX}, got {val!r}"
        )
    return val


def _validate_cost(name: str, val: Any) -> float | None:
    """Cost must be None or a finite, non-negative real number (no bool/str)."""
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a finite number >= 0 or None, got {val!r}")
    try:
        fval = float(val)
    except OverflowError:
        # Huge int: not representable as float; still the documented
        # ValueError, never a bare OverflowError. (No {val!r} here: repr of
        # an absurdly long int can itself fail.)
        raise ValueError(
            f"{name} must be a finite number >= 0 or None, "
            "got an integer too large to represent as a float"
        ) from None
    if not math.isfinite(fval) or fval < 0:
        raise ValueError(f"{name} must be a finite number >= 0 or None, got {val!r}")
    return fval


def _validate_text(name: str, val: Any, *, allow_empty: bool = True) -> str:
    if not isinstance(val, str):
        raise ValueError(f"{name} must be a string, got {val!r}")
    if not allow_empty and not val.strip():
        raise ValueError(f"{name} must be a non-empty string, got {val!r}")
    return val


def _validate_optional_id(name: str, val: Any) -> str | None:
    """Optional identifier: None stays None; otherwise a non-empty string.

    The stripped value is stored so ' x ' and 'x' cannot become two ids.
    """
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{name} must be a non-empty string or None, got {val!r}")
    return val.strip()


def _validate_enum(name: str, val: Any, valid: frozenset) -> str:
    if not isinstance(val, str) or val not in valid:
        raise ValueError(f"{name} must be one of {sorted(valid)}, got {val!r}")
    return val


def _validate_timestamp(name: str, val: Any) -> str:
    """created_at_utc must be an ISO-8601 string (reports compare it lexically)."""
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{name} must be a non-empty ISO-8601 string, got {val!r}")
    text = val.strip()
    try:
        parsed = datetime.fromisoformat(
            text.replace("Z", "+00:00") if text.endswith("Z") else text
        )
    except ValueError:
        raise ValueError(f"{name} must be an ISO-8601 timestamp, got {val!r}") from None
    # Normalize to UTC 'Z' form so lexical comparison in reports is correct
    # even when callers supply offsets; naive timestamps are treated as UTC.
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.isoformat(timespec="milliseconds") + "Z"


def _validate_meta(meta: Any) -> str:
    """Serialize meta, rejecting non-dicts, non-string keys and non-JSON values.

    Always raises ValueError (never a bare TypeError from json) so callers have
    one documented error type for bad input.
    """
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise ValueError(f"meta must be a dict or None, got {meta!r}")
    for key in meta:
        if not isinstance(key, str):
            raise ValueError(f"meta keys must be strings, got {key!r}")
    try:
        return json.dumps(meta, ensure_ascii=False, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"meta must be JSON-serializable with finite numbers: {exc}") from None


def _validate_price_map(pm: Any, *, origin: str) -> dict[str, dict[str, float]]:
    """Validate an in-memory price map; raise PriceMapError on any bad rate."""
    if not isinstance(pm, dict):
        raise PriceMapError(f"price map from {origin} must be an object, got {type(pm).__name__}")
    for model, rates in pm.items():
        if not isinstance(model, str) or not model:
            raise PriceMapError(f"price map from {origin} has invalid model key {model!r}")
        if not isinstance(rates, dict):
            raise PriceMapError(f"price map rates for {model!r} from {origin} must be an object")
        for key in _RATE_KEYS:
            if key in rates:
                val = rates[key]
                if isinstance(val, bool) or not isinstance(val, (int, float)):
                    raise PriceMapError(
                        f"price map rate {model!r}.{key} from {origin} must be a finite "
                        f"number >= 0, got {val!r}"
                    )
                try:
                    fval = float(val)
                except OverflowError:
                    # Huge int rate: PriceMapError per contract, not a bare
                    # OverflowError (and no {val!r}: repr may itself fail).
                    raise PriceMapError(
                        f"price map rate {model!r}.{key} from {origin} must be a finite "
                        "number >= 0, got an integer too large to represent as a float"
                    ) from None
                if not math.isfinite(fval) or fval < 0:
                    raise PriceMapError(
                        f"price map rate {model!r}.{key} from {origin} must be a finite "
                        f"number >= 0, got {val!r}"
                    )
    return pm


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


def _resolve_costs(
    *,
    model: str,
    in_tok: int,
    cr_tok: int,
    cw_tok: int,
    out_tok: int,
    estimated_cost_usd: Any,
    actual_cost_usd: Any,
    cost_source: Any,
    price_map: dict[str, dict[str, float]] | None,
) -> tuple[float | None, float | None, str]:
    """Enforce cost_source <-> cost-field consistency.

    Allowed combinations (est = estimated_cost_usd, act = actual_cost_usd):
      unpriced            : est is None and act is None
      price_map_estimate  : est is not None and act is None
      actual_billed       : act is not None (est may also be present as the
                            price-map comparison figure, never as the bill)
    An explicit cost_source is honoured strictly: claiming an estimate that
    cannot be produced, or a bill that was not supplied, is an error rather
    than a silent downgrade. Explicit "unpriced" suppresses auto-estimation.
    """
    if price_map is not None:
        _validate_price_map(price_map, origin="argument")
    est = _validate_cost("estimated_cost_usd", estimated_cost_usd)
    act = _validate_cost("actual_cost_usd", actual_cost_usd)
    source = None
    if cost_source is not None:
        source = _validate_enum("cost_source", cost_source, VALID_COST_SOURCES)

    if est is None and source != "unpriced" and model:
        est, _auto = estimate_cost_usd(
            model,
            input_tokens=in_tok,
            cache_read_tokens=cr_tok,
            cache_write_tokens=cw_tok,
            output_tokens=out_tok,
            price_map=price_map,
        )

    if source is None:
        if act is not None:
            source = "actual_billed"
        elif est is not None:
            source = "price_map_estimate"
        else:
            source = "unpriced"

    if source == "unpriced" and (est is not None or act is not None):
        raise ValueError(
            "cost_source='unpriced' requires estimated_cost_usd and "
            f"actual_cost_usd to be None, got estimated={est!r} actual={act!r}"
        )
    if source == "price_map_estimate" and act is not None:
        raise ValueError(
            "actual_cost_usd is set but cost_source='price_map_estimate'; "
            "a real billed cost must use cost_source='actual_billed'"
        )
    if source == "price_map_estimate" and est is None:
        raise ValueError(
            "cost_source='price_map_estimate' but no estimate is available "
            f"(model {model!r} has no price and none was supplied)"
        )
    if source == "actual_billed" and act is None:
        raise ValueError(
            "cost_source='actual_billed' requires actual_cost_usd to be set"
        )
    return est, act, source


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

_DELTA_KINDS = ("delta", "session-delta", "usage-delta")
_TOKEN_FIELDS = (
    ("input", "input_tokens"),
    ("cacheRead", "cache_read_tokens"),
    ("cacheWrite", "cache_write_tokens"),
    ("output", "output_tokens"),
    ("reasoning", "reasoning_tokens"),
)


def _ledger_optional_text(row: dict, *keys: str) -> str:
    """First present non-None of keys must be a string; absent -> ''."""
    for key in keys:
        if key in row and row[key] is not None:
            return _validate_text(key, row[key])
    return ""


def _ledger_id_text(row: dict, *keys: str) -> str:
    """Identifier field: string, or int losslessly stringified; else invalid."""
    for key in keys:
        if key in row and row[key] is not None:
            val = row[key]
            if isinstance(val, bool) or not isinstance(val, (str, int)):
                raise ValueError(f"{key} must be a string or integer id, got {val!r}")
            return str(val).strip()
    return ""


def _parse_ledger_row(row: dict) -> dict[str, Any]:
    """Validate one delta row into record_span kwargs. Raises ValueError.

    Strict per-field: token/latency values must be non-negative ints (floats,
    numeric strings, bools, nulls and negatives are rejected, never coerced
    or clamped); a delta row must carry a tokens object and a seat; text
    fields present with the wrong type are rejected. Absent optional token
    sub-fields default to 0; absent model/provider/task stay empty.
    """
    seat_raw = None
    for key in ("seat", "person", "agent"):
        if key in row and row[key] is not None:
            seat_raw = _validate_text(key, row[key], allow_empty=False)
            break
    if seat_raw is None:
        raise ValueError("delta row has no seat/person/agent")

    if "tokens" not in row or not isinstance(row["tokens"], dict):
        raise ValueError(f"tokens must be an object, got {row.get('tokens')!r}")
    toks = row["tokens"]
    token_kwargs: dict[str, int] = {}
    for ledger_key, span_key in _TOKEN_FIELDS:
        if ledger_key in toks:
            token_kwargs[span_key] = _validate_non_neg_int(f"tokens.{ledger_key}", toks[ledger_key])
        else:
            token_kwargs[span_key] = 0

    latency = 0
    if "latencyMs" in row:
        latency = _validate_non_neg_int("latencyMs", row["latencyMs"])

    ts = None
    for key in ("ts", "at"):
        if key in row and row[key] is not None:
            ts = _validate_timestamp(key, row[key])
            break

    return {
        "seat": seat_raw.strip(),
        "model": _ledger_optional_text(row, "model"),
        "provider": _ledger_optional_text(row, "provider"),
        "task_id": _ledger_id_text(row, "taskId", "task_id"),
        "trace_hint": _ledger_id_text(row, "sessionId", "traceId"),
        "raw_id": _ledger_id_text(row, "id", "rowId"),
        "latency_ms": latency,
        "created_at_utc": ts,
        **token_kwargs,
    }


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
    stats = {
        "imported": 0,
        "skipped_duplicate": 0,
        "skipped_non_delta": 0,
        "malformed": 0,
        "rejected": 0,
    }
    for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            stats["malformed"] += 1
            continue
        if not isinstance(row, dict):
            stats["malformed"] += 1
            continue
        kind = row.get("kind")
        if kind not in _DELTA_KINDS:
            stats["skipped_non_delta"] += 1
            continue
        try:
            parsed = _parse_ledger_row(row)
        except ValueError:
            stats["rejected"] += 1
            continue
        raw_id = parsed.pop("raw_id")
        trace_hint = parsed.pop("trace_hint")
        if not raw_id:
            raw_id = hashlib.sha256(f"{idx}|{line}".encode("utf-8")).hexdigest()[:16]
        sid = f"ledger-{raw_id}"
        try:
            _, inserted = record_span(
                conn,
                span_id=sid,
                trace_id=trace_hint or sid,
                operation="ledger_backfill",
                outcome="ok",
                meta={"backfill_kind": kind},
                price_map=pm,
                **parsed,
            )
        except ValueError:
            # record_span re-validates everything; a ValueError here means the
            # row itself is invalid (database errors are sqlite3.Error and
            # propagate as systemic failures).
            stats["rejected"] += 1
            continue
        if inserted:
            stats["imported"] += 1
            continue
        # Duplicate id: identical re-import is a skip; conflicting content
        # under the same id is data corruption and must be counted, not hidden.
        existing = conn.execute(
            "SELECT seat, task_id, provider, model, input_tokens, cache_read_tokens,"
            " cache_write_tokens, output_tokens, reasoning_tokens, latency_ms"
            " FROM spans WHERE span_id = ?",
            (sid,),
        ).fetchone()
        expected = (
            parsed["seat"], parsed["task_id"], parsed["provider"], parsed["model"],
            parsed["input_tokens"], parsed["cache_read_tokens"],
            parsed["cache_write_tokens"], parsed["output_tokens"],
            parsed["reasoning_tokens"], parsed["latency_ms"],
        )
        if existing is not None and tuple(existing) == expected:
            stats["skipped_duplicate"] += 1
        else:
            stats["rejected"] += 1
    return stats
