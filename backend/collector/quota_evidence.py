"""Read-only quota evidence shared by the HUD, collector and authorized routing.

A provider name alone is not an account identity. Only a trusted local
model-sources quotaProvider association opts a quota pool into this gate.
"""
import datetime
import json
import math
import os
from pathlib import Path

LOW_PCT = 10
DEFAULT_MAX_AGE = 900


def age_seconds(value, now=None):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value)
        current = now if now is not None else datetime.datetime.now(datetime.timezone.utc)
        if (parsed.tzinfo is None or parsed.utcoffset() is None
                or not isinstance(current, datetime.datetime)
                or current.tzinfo is None or current.utcoffset() is None):
            return None
        return (current.astimezone(datetime.timezone.utc)
                - parsed.astimezone(datetime.timezone.utc)).total_seconds()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def max_age():
    try:
        n = float(os.environ.get("BOT_QUOTA_MAX_AGE_SEC", DEFAULT_MAX_AGE))
        if 0 < n <= DEFAULT_MAX_AGE:
            return n
    except ValueError:
        pass
    return DEFAULT_MAX_AGE


def freshness(quota, now=None):
    if not isinstance(quota, dict):
        return "quota_missing_or_invalid"
    if quota.get("refreshFailed"):
        return "quota_refresh_failed"
    age = age_seconds(quota.get("fetched_at"), now)
    if age is None or age < 0 or age > max_age():
        return "quota_stale_or_invalid_time"
    return None


def read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def number(value, low=0, high=100):
    if type(value) not in (int, float) or not low <= value <= high:
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


def reset_instant(value):
    """Parse a timezone-qualified ISO 8601 reset instant; never guess a unit."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def provider_row(quota, provider):
    rows = quota.get("providers") if isinstance(quota, dict) else None
    matches = [p for p in rows if isinstance(p, dict) and p.get("provider") == provider] if isinstance(rows, list) else []
    return matches[0] if len(matches) == 1 else None


def route_evidence(quota, provider, model, now=None):
    """Conservative quota status for one explicit provider/model association.

    Percentages retain their actual window; unknown or ambiguous lanes cannot
    certify a fallback. Quota alone does not prove a CLI is logged in or ready.
    """
    result = {"status": "quota_unmapped", "weekRemainPct": None,
              "limitingRemainPct": None, "windows": []}
    if not provider:
        return result
    if freshness(quota, now):
        return {**result, "status": "stale"}
    row = provider_row(quota, provider)
    if not row:
        return {**result, "status": "provider_missing"}
    if row.get("ok") is not True:
        status = row.get("status")
        return {**result, "status": status if status in ("pending_registration", "read_failed") else "read_failed"}
    lanes = row.get("lanes")
    if not isinstance(lanes, list):
        lanes = []
    if provider == "minimax":
        lanes = [l for l in lanes if isinstance(l, dict) and l.get("model") == model]
        if len(lanes) != 1:
            return {**result, "status": "quota_unknown"}
    current = now or datetime.datetime.now(datetime.timezone.utc)
    current = current.astimezone(datetime.timezone.utc)
    known, invalid = [], False
    for lane in lanes:
        if not isinstance(lane, dict):
            invalid = True
            continue
        w = lane.get("window")
        values = []
        reset_field = ("next_reset_time" if provider == "glm" else
                       "resets_at" if provider in ("opencode-go", "kimi") else None)
        reset_at = None
        if reset_field and lane.get(reset_field) is not None:
            reset_at = reset_instant(lane[reset_field])
            if reset_at is None or reset_at <= current:
                invalid = True
        if provider == "minimax":
            values = [("5h", number(lane.get("remain_5h_pct"))),
                      ("weekly", number(lane.get("remain_week_pct")))]
        elif provider == "glm" and type(lane.get("unit")) is int:
            used = number(lane.get("percentage"))
            values = [("weekly" if lane["unit"] == 6 else "unit-" + str(lane["unit"]),
                       None if used is None else 100 - used)]
        elif provider == "opencode-go" and w in ("rolling", "weekly", "monthly"):
            used = number(lane.get("used_pct"))
            values = [(w, None if used is None else 100 - used)]
        elif provider == "kimi" and w in ("limit_5h", "limit_7d", "limit_month_total"):
            used = number(lane.get("used_ratio"), 0, 1)
            values = [("weekly" if w == "limit_7d" else w, None if used is None else 100 * (1 - used))]
        elif provider in ("qoder", "qoder-cn") and w == "credits":
            total = number(lane.get("total"), 0, float("inf"))
            rem = number(lane.get("remaining"), 0, total) if total and math.isfinite(total) else None
            used = number(lane.get("used"), 0, total) if total and math.isfinite(total) else None
            if rem is None and lane.get("remaining") is None and used is not None:
                rem = total - used
            if rem is not None and used is not None and not math.isclose(rem + used, total):
                rem = None
            expires = lane.get("expires_at")
            # No assumption about numeric timestamp units or unrecognized formats.
            if expires is not None:
                delta = age_seconds(expires, now)
                if delta is None or delta >= 0:
                    rem = None
            values = [("credits", 100 * (rem / total) if rem is not None else None)]
        else:
            invalid = True
        for window, remain in values:
            if remain is None:
                invalid = True
            else:
                evidence = {"window": window, "remainPct": remain}
                if reset_at is not None:
                    evidence["resetAt"] = reset_at.isoformat()
                known.append(evidence)
    result["windows"] = known
    all_values = [w["remainPct"] for w in known]
    weeks = [w["remainPct"] for w in known if w["window"] == "weekly"]
    result["weekRemainPct"] = min(weeks) if weeks else None
    result["limitingRemainPct"] = min(all_values) if all_values else None
    if any(v < LOW_PCT for v in all_values):
        result["status"] = "low_quota"
    elif not known or invalid or (provider not in ("qoder", "qoder-cn") and not weeks):
        result["status"] = "quota_unknown"
    else:
        result["status"] = "quota_ok"
    return result
