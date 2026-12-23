"""Shared span field validation and cost-source consistency rules."""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any, Callable

VALID_OUTCOMES = frozenset({"ok", "error", "rejected", "timeout"})
VALID_COST_SOURCES = frozenset({"price_map_estimate", "actual_billed", "unpriced"})
_RATE_KEYS = ("inputPer1M", "cacheReadPer1M", "cacheWritePer1M", "outputPer1M")


class PriceMapError(ValueError):
    """Price map exists but is unreadable/corrupt/invalid.

    Distinct from a *missing* price map (which yields {} / unpriced) so a
    broken config can never masquerade as "model has no price".
    """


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


def _resolve_costs(
    *,
    estimate_cost_usd: Callable[..., tuple[float | None, str]],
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
