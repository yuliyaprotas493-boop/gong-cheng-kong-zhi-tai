#!/usr/bin/env python3
"""Production telemetry hook wiring dispatch & ACP exits into genai_spans (Cutover 1).

Design invariants:
- Fail-open for caller stability: telemetry DB/IO errors never crash dispatch or ACP;
  every failure increments an explicit degraded counter (never silent `except: pass`).
- Zero-code rollback switch: set `GENAI_SPANS_DISABLE=1` to bypass writes immediately.
- Strict Hubu accounting: never fabricates token counts or actual billed USD.
"""
from __future__ import annotations

import math
import os
import sys
import threading
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import genai_spans  # noqa: E402

_LOCK = threading.Lock()
_DEGRADED: dict[str, int] = {}


def _disabled() -> bool:
    return os.environ.get("GENAI_SPANS_DISABLE", "").strip().lower() in ("1", "true", "yes")


def _resolve_db_path(db_path: str | Path | None = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    env_p = os.environ.get("GENAI_SPANS_DB", "").strip()
    return Path(env_p) if env_p else genai_spans.DEFAULT_DB_PATH


def _mark_degraded(site: str, exc: Exception) -> None:
    key = f"{site}:{type(exc).__name__}"
    with _LOCK:
        _DEGRADED[key] = _DEGRADED.get(key, 0) + 1


def degraded_counts() -> dict[str, int]:
    with _LOCK:
        return dict(_DEGRADED)


def reset_degraded_counts() -> None:
    with _LOCK:
        _DEGRADED.clear()


def _non_neg_int(val: Any) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        return 0
    return max(0, int(val))


def _latency_ms(secs: Any) -> int:
    if isinstance(secs, bool) or not isinstance(secs, (int, float)) or not math.isfinite(secs):
        return 0
    return max(0, int(round(float(secs) * 1000)))


def _dispatch_outcome(result: dict[str, Any]) -> tuple[str, str]:
    if result.get("ok"):
        return "ok", ""
    tail = str(result.get("tail") or "")
    low = tail.lower()
    if result.get("limited"):
        return "error", "rate_limited"
    if "timed out" in low or "timeout" in low:
        return "timeout", "subprocess_timeout"
    if "empty content" in low:
        return "error", "empty_content"
    return "error", "dispatch_failed"


def _record_dispatch_result(
    result: dict[str, Any],
    *,
    task: dict[str, Any] | None = None,
    db_path: str | Path | None = None,
) -> str | None:
    """Record one dispatch.py attempt result into genai-spans.sqlite3."""
    if _disabled():
        return None
    if not isinstance(result, dict):
        _mark_degraded("record_dispatch_result", TypeError("result not dict"))
        return None
    outcome, err_code = _dispatch_outcome(result)
    raw_seat = str((task.get("seat") if isinstance(task, dict) else None) or "").strip() or str(result.get("seat") or "").strip()
    seat = raw_seat or "dispatch"
    task_id = str(result.get("id") or (task or {}).get("id") or "")
    model = str(result.get("model") or "")
    provider = str(result.get("bucket") or "opencode")
    latency_ms = _latency_ms(result.get("secs"))
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    token_vals = [_non_neg_int(usage.get(k, usage.get(alt))) for k, alt in
                  (("input_tokens", "input"), ("cache_read_tokens", "cacheRead"),
                   ("cache_write_tokens", "cacheWrite"), ("output_tokens", "output"),
                   ("reasoning_tokens", "reasoning"))]
    usage_missing = not any(isinstance(usage.get(k, usage.get(alt)), (int, float))
                            and not isinstance(usage.get(k, usage.get(alt)), bool)
                            and math.isfinite(usage.get(k, usage.get(alt)))
                            for k, alt in (("input_tokens", "input"), ("output_tokens", "output")))

    conn = None
    try:
        conn = genai_spans.open_db(_resolve_db_path(db_path))
        sid, _ = genai_spans.record_span(
            conn,
            seat=seat,
            task_id=task_id,
            operation="dispatch",
            provider=provider,
            model=model,
            input_tokens=token_vals[0], cache_read_tokens=token_vals[1],
            cache_write_tokens=token_vals[2], output_tokens=token_vals[3],
            reasoning_tokens=token_vals[4],
            latency_ms=latency_ms,
            outcome=outcome,
            error_code=err_code,
            meta={"limited": bool(result.get("limited")), "bucket": provider, "usage_missing": usage_missing, "seat_known": bool(raw_seat)},
        )
        return sid
    except Exception as exc:
        _mark_degraded("record_dispatch_result", exc)
        return None
    finally:
        if conn is not None:
            try: conn.close()
            except Exception as exc: _mark_degraded("conn_close", exc)


def _record_acp_probe(
    out: dict[str, Any],
    *,
    seat: str = "acp-probe",
    db_path: str | Path | None = None,
) -> str | None:
    """Record one acp_client.probe() prompt execution into genai-spans.sqlite3."""
    if _disabled():
        return None
    if not isinstance(out, dict):
        _mark_degraded("record_acp_probe", TypeError("out not dict"))
        return None
    ok = bool(out.get("ok"))
    err_str = str(out.get("err") or "")
    if ok:
        outcome, err_code = "ok", ""
    elif "timeout" in err_str.lower():
        outcome, err_code = "timeout", str(out.get("stage") or "acp_timeout")
    else:
        outcome, err_code = "error", str(out.get("stage") or "acp_error")
    latency_ms = _latency_ms(out.get("sec"))
    model = str(out.get("currentModel") or out.get("defaultModel") or "")
    provider = str(out.get("provider") or "acp")

    conn = None
    try:
        conn = genai_spans.open_db(_resolve_db_path(db_path))
        sid, _ = genai_spans.record_span(
            conn,
            seat=seat,
            operation="acp_probe",
            provider=provider,
            model=model,
            latency_ms=latency_ms,
            outcome=outcome,
            error_code=err_code,
            meta={"stage": str(out.get("stage") or ""), "stopReason": str(out.get("stopReason") or ""), "usage_missing": True, "seat_known": seat != "acp-probe"},
        )
        return sid
    except Exception as exc:
        _mark_degraded("record_acp_probe", exc)
        return None
    finally:
        if conn is not None:
            try: conn.close()
            except Exception as exc: _mark_degraded("conn_close", exc)


def sync_cost_ledger_to_spans(
    *,
    ledger_path: str | Path | None = None,
    db_path: str | Path | None = None,
) -> dict[str, int] | None:
    """Idempotently mirror cost-ledger.jsonl token deltas into genai-spans.sqlite3."""
    if _disabled():
        return None
    conn = None
    try:
        lpath = Path(ledger_path) if ledger_path else (HERE / "cost-ledger.jsonl")
        conn = genai_spans.open_db(_resolve_db_path(db_path))
        return genai_spans.import_from_cost_ledger(conn, lpath)
    except Exception as exc:
        _mark_degraded("sync_cost_ledger", exc)
        return None
    finally:
        if conn is not None:
            try: conn.close()
            except Exception as exc: _mark_degraded("conn_close", exc)


def record_dispatch_result(result, **kw):
    """End-to-end fail-open wrapper: telemetry never escapes into dispatch."""
    try:
        return _record_dispatch_result(result, **kw)
    except Exception as exc:
        _mark_degraded("record_dispatch_result_outer", exc)
        return None


def record_acp_probe(out, **kw):
    """End-to-end fail-open wrapper: telemetry never escapes into ACP probe."""
    try:
        return _record_acp_probe(out, **kw)
    except Exception as exc:
        _mark_degraded("record_acp_probe_outer", exc)
        return None
