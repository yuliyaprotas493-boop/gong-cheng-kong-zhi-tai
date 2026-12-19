"""Read-only quota evidence shared by the HUD, collector and authorized routing.

A provider name alone is not an account identity. Only a trusted local
model-sources quotaProvider association opts a quota pool into this gate.
"""
import datetime
import json
import math
import os
import subprocess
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


def _freshness_python(quota, now=None):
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


def _route_evidence_python(quota, provider, model, now=None):
    """Conservative quota status for one explicit provider/model association.

    Percentages retain their actual window; unknown or ambiguous lanes cannot
    certify a fallback. Quota alone does not prove a CLI is logged in or ready.
    """
    result = {"status": "quota_unmapped", "weekRemainPct": None,
              "limitingRemainPct": None, "windows": []}
    if not provider:
        return result
    if _freshness_python(quota, now):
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
        exact = [l for l in lanes if isinstance(l, dict) and l.get("model") == model]
        if len(exact) == 1:
            lanes = exact
        elif (isinstance(model, str) and model.startswith("minimax/")
              and len([l for l in lanes if isinstance(l, dict)
                       and l.get("model") == "general"]) == 1):
            # Coding-plan remains report one aggregate "general" lane, not
            # per-model lanes. Mapping it onto an ACP model name is only
            # reached via a trusted quotaProvider association declared by
            # the operator (same-pool assertion); without that declaration
            # this code is never called for the route.
            lanes = [l for l in lanes if isinstance(l, dict)
                     and l.get("model") == "general"]
        else:
            return {**result, "status": "quota_unknown"}
    if provider == "antigravity":
        # agy usage lanes are model-group lanes. Only gemini-* models map
        # to the Gemini group; claude-*/gpt-* are not authorized on agy.
        if not (isinstance(model, str) and model.startswith("gemini-")):
            return {**result, "status": "quota_unknown"}
        lanes = [l for l in lanes if isinstance(l, dict)
                 and "Gemini" in str(l.get("model") or "")]
        if not lanes:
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
                       "resets_at" if provider in ("opencode-go", "kimi", "antigravity")
                       else None)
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
        elif provider == "antigravity" and isinstance(w, str) and (
                "Weekly" in w or "Five Hour" in w):
            values = [("weekly" if "Weekly" in w else "5h",
                       number(lane.get("remain_pct")))]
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


# ---- Rust 单判定薄壳 (加速Rust续) ----
# route_evidence/freshness 判定唯一来源 console-core
# quota-evidence-check; 本模块只提取事实 (ISO 时间解析、env max_age、
# now epoch、reset/expires 时间事实、数值 int/float 标签)。
# age_seconds/max_age/reset_instant/read_json 为事实提取留 Python。
# 二进制缺失/超时/畸形 fail-closed (freshness 报不可用、route
# quota_unknown), 不回落 Python 造绿。回滚
# QUOTA_EVIDENCE_RUST_CHECK=0 纯 Python 降级非等价, 只许限时应急。
ENGINE = "python" if os.environ.get("QUOTA_EVIDENCE_RUST_CHECK", "").strip() == "0" else "rust"
DEGRADED = ENGINE == "python"
LAST_RUST_ERROR = None
_RUST_TIMEOUT_SEC = 2


def _console_core_bin():
    env = os.environ.get("CONSOLE_CORE_BIN", "").strip()
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[1] / "core-rust" / "target" / "release" / "console-core"


def _encode(v):
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, int):
        out = {"__pnum": True, "kind": "int",
               "repr": str(v) if v.bit_length() <= 14000 else ""}
        try:
            out["value"] = float(v)
        except OverflowError:
            # float 溢出的巨整数: number() isfinite 溢出必拒, 编码 inf 保拒判
            out["value"] = 0
            out["special"] = "inf" if v > 0 else "-inf"
        return out
    if isinstance(v, float):
        out = {"__pnum": True, "kind": "float"}
        if math.isfinite(v):
            out["value"] = v
        else:
            out["value"] = 0
            out["special"] = "nan" if math.isnan(v) else ("inf" if v > 0 else "-inf")
        return out
    if isinstance(v, list):
        return [_encode(x) for x in v]
    if isinstance(v, dict):
        # 保留键转义防标签碰撞: __pnum/__other_type/转义前缀开头的键加前缀,
        # Rust 判定不读这些键, 转义后伪造标签不再被认作数值标签。
        out = {}
        for k, x in v.items():
            key = str(k)
            if key in ("__pnum", "__other_type") or key.startswith("\x00"):
                key = "\x00" + key
            out[key] = _encode(x)
        return out
    return {"__other_type": type(v).__name__}


def _lane_facts(quota, provider, now):
    row = provider_row(quota, provider)
    lanes = row.get("lanes") if row else None
    if not isinstance(lanes, list):
        return []
    reset_field = ("next_reset_time" if provider == "glm" else
                   "resets_at" if provider in ("opencode-go", "kimi", "antigravity")
                   else None)
    facts = []
    for lane in lanes:
        fact = {}
        if isinstance(lane, dict):
            fact["modelStr"] = str(lane.get("model") or "")
            if reset_field and lane.get(reset_field) is not None:
                fact["resetPresent"] = True
                reset_at = reset_instant(lane[reset_field])
                fact["resetEpoch"] = reset_at.timestamp() if reset_at else None
                fact["resetIso"] = reset_at.isoformat() if reset_at else None
            if lane.get("expires_at") is not None:
                fact["expiresPresent"] = True
                fact["expiresDelta"] = age_seconds(lane["expires_at"], now)
        facts.append(fact)
    return facts


def _quota_case(quota, provider, model, now, mode):
    if isinstance(now, datetime.datetime) and now.tzinfo is not None \
            and now.utcoffset() is not None:
        now_epoch = now.timestamp()
    elif now is None:
        now_epoch = datetime.datetime.now(datetime.timezone.utc).timestamp()
    else:
        now_epoch = 0
    return {
        "mode": mode,
        "quota": _encode(quota),
        "provider": _encode(provider),
        "model": _encode(model),
        "fetchedAge": age_seconds(quota.get("fetched_at"), now)
        if isinstance(quota, dict) else None,
        "maxAge": max_age(),
        "nowEpoch": now_epoch,
        "laneFacts": _lane_facts(quota, provider, now) if mode == "route" else [],
    }


def _run_quota_rust(cases):
    binp = _console_core_bin()
    if not binp.is_file() or not os.access(binp, os.X_OK):
        return None, f"binary_missing_or_not_executable: {binp}"
    try:
        proc = subprocess.run(
            [str(binp), "quota-evidence-check", "--stdin"],
            input=json.dumps({"cases": cases}, ensure_ascii=False),
            capture_output=True, text=True, timeout=_RUST_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return None, f"timeout_{_RUST_TIMEOUT_SEC}s"
    except (OSError, UnicodeEncodeError) as exc:
        return None, f"spawn_error: {exc}"
    try:
        doc = json.loads(proc.stdout)
    except (json.JSONDecodeError, ValueError):
        return None, f"malformed_output: {(proc.stdout or '').strip()[:200]}"
    if proc.returncode != 0 or not isinstance(doc, dict) or doc.get("ok") is not True \
            or not isinstance(doc.get("results"), list) \
            or len(doc["results"]) != len(cases):
        return None, f"rc={proc.returncode}: {str(doc)[:200]}"
    return doc["results"], None


def _decode_num(v):
    if not isinstance(v, dict):
        return None
    return int(v["value"]) if v.get("kind") == "int" else float(v["value"])


def freshness(quota, now=None):
    global LAST_RUST_ERROR
    if DEGRADED:
        return _freshness_python(quota, now)
    results, err = _run_quota_rust([_quota_case(quota, None, None, now, "freshness")])
    if err:
        LAST_RUST_ERROR = err
        return "quota_rust_unavailable"
    LAST_RUST_ERROR = None
    return results[0].get("freshness")


def route_evidence(quota, provider, model, now=None):
    global LAST_RUST_ERROR
    if DEGRADED:
        return _route_evidence_python(quota, provider, model, now)
    results, err = _run_quota_rust([_quota_case(quota, provider, model, now, "route")])
    if err:
        LAST_RUST_ERROR = err
        return {"status": "quota_unknown", "weekRemainPct": None,
                "limitingRemainPct": None, "windows": []}
    LAST_RUST_ERROR = None
    r = results[0]
    windows = []
    for w in r.get("windows", []):
        item = {"window": w["window"], "remainPct": _decode_num(w["remainPct"])}
        if "resetAt" in w:
            item["resetAt"] = w["resetAt"]
        windows.append(item)
    return {"status": r["status"],
            "weekRemainPct": _decode_num(r.get("weekRemainPct")),
            "limitingRemainPct": _decode_num(r.get("limitingRemainPct")),
            "windows": windows}
