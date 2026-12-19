"""Isolated checks integrated (MiniMax编码3), wired into production
callers (MiniMax编码4). Base functions mechanically assembled from
MiniMax编码2/DeepSeek final isolated modules, unittest classes stripped.
Glue functions appended from MiniMax/DeepSeek编码3 routes.

Production callers (advisory cross-checks only; existing verdicts stay
the single source of truth, no dual judging):
- queue_plan -> scripts/succession_probe.py queue.isolated_queue_plan
  (target=1, same counts as assess_from_counts; inconsistency or
  import/compute failure is named in warning/degraded, wake and
  reserve_needed unchanged).
- health_summary -> scripts/alarm_schedule.py probe.health_summary
  (tick/probe-tick output; thresholds 900/3600 differ from existing
  health>300s/quota>7200s alarms, advisory_only, emit/resolve/exit
  unchanged).
- receipt_verdict NOT wired: sampled 126 production receipts all
  false-block (evidence is a list, it requires str; result values
  like conditional_pass/通过 rejected). See MiniMax编码4 evidence."""
from __future__ import annotations
import math
import re
from decimal import Decimal

# --- alarm_window (MiniMax编码2路B, rework-a final): rework-a/alarm_window.py ---
def _valid_nonnegative(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return False
    if isinstance(value, int):
        return value >= 0
    if isinstance(value, Decimal):
        return value.is_finite() and value >= 0
    return math.isfinite(value) and value >= 0

def classify_alarm_age(age_seconds, warn_after=900, crit_after=3600):
    if not (_valid_nonnegative(warn_after) and _valid_nonnegative(crit_after)):
        raise ValueError("thresholds must be finite, non-negative numbers")
    if warn_after >= crit_after:
        raise ValueError("warn_after must be less than crit_after")
    if not _valid_nonnegative(age_seconds):
        return {"level": "unknown", "age": None}
    age = age_seconds
    if age_seconds < warn_after:
        level = "fresh"
    elif age_seconds < crit_after:
        level = "warn"
    else:
        level = "critical"
    return {"level": level, "age": age}

# --- receipt_path_check (MiniMax编码2路C): receipt_path_check.py ---
def check_evidence_path(path) -> list[str]:
    if not isinstance(path, str):
        return ["not_str"]

    errors = []
    if not path.strip():
        errors.append("empty")
    if "\x00" in path:
        errors.append("nul")
    if path.startswith("/"):
        errors.append("absolute")
    if path.startswith("~"):
        errors.append("home")
    if "\\" in path:
        errors.append("backslash")
    if re.match(r"[A-Za-z]:", path):
        errors.append("drive")

    segments = path.split("/")
    if ".." in segments:
        errors.append("parent")
    if any(segment in ("", ".") for segment in segments):
        errors.append("dot_segment")
    return errors

# --- quota_freshness2 (DeepSeek编码2路a): deepseek-a/quota_freshness2.py ---
def _is_threshold(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        return False
    if isinstance(v, float):
        return math.isfinite(v) and v >= 0
    if isinstance(v, Decimal):
        return v.is_finite() and v >= 0
    return v >= 0

def freshness(age_seconds, fresh_within=900, stale_within=3600):
    if not (_is_threshold(fresh_within) and _is_threshold(stale_within)):
        raise ValueError("thresholds must be finite non-negative numbers")
    if fresh_within > stale_within:
        raise ValueError("fresh_within must not exceed stale_within")
    if isinstance(age_seconds, bool) or not isinstance(age_seconds, (int, float, Decimal)):
        return "unknown"
    if isinstance(age_seconds, float) and not math.isfinite(age_seconds):
        return "unknown"
    if isinstance(age_seconds, Decimal) and not age_seconds.is_finite():
        return "unknown"
    if age_seconds < 0:
        return "unknown"
    if age_seconds <= fresh_within:
        return "fresh"
    if age_seconds <= stale_within:
        return "stale"
    return "expired"

# --- receipt_binding2 (DeepSeek路b, rework-c final): rework-c/receipt_binding2.py ---
def check_receipt(doc, task_id, seat):
    if not isinstance(doc, dict):
        return ['not_dict']
    errors = []
    if 'schema' not in doc or doc['schema'] != 'console-receipt/v1':
        errors.append('bad_schema')
    if 'task_id' not in doc or doc['task_id'] != task_id:
        errors.append('task_mismatch')
    if 'seat' not in doc or doc['seat'] != seat:
        errors.append('seat_mismatch')
    if doc.get('result') not in ('pass', 'conditional', 'reject'):
        errors.append('bad_result')
    ev = doc.get('evidence')
    ok = isinstance(ev, str) and bool(ev.strip())
    if ok:
        ok = not (ev.startswith(('/', '~')) or '\\' in ev or '\x00' in ev
                  or (len(ev) >= 2 and ev[0].isalpha() and ev[1] == ':')
                  or any(p in ('', '.', '..') or not p.strip() for p in ev.split('/')))
    if not ok:
        errors.append('bad_evidence')
    return errors

# --- queue_reserve2 (DeepSeek路c): deepseek-c/queue_reserve2.py ---
def _check(name, value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative int")
    return value

def reserve_status(dispatchable, nominal, running, target=4):
    dispatchable = _check("dispatchable", dispatchable)
    nominal = _check("nominal", nominal)
    running = _check("running", running)
    target = _check("target", target)
    gap = max(0, target - running - dispatchable)
    reserve_needed = gap > 0
    reserve_blocked = reserve_needed and nominal > dispatchable
    return {
        "dispatchable": dispatchable,
        "nominal": nominal,
        "running": running,
        "target": target,
        "gap": gap,
        "reserve_needed": reserve_needed,
        "reserve_blocked": reserve_blocked,
    }

# --- backlog_score2 (DeepSeek路d, rework-b final): rework-b/backlog_score2.py ---
BASE = {"待审": (30, "status_pending_review"), "封驳返工": (40, "status_rework"), "阻塞": (10, "status_blocked")}

def _number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        raise ValueError("invalid number")
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError("non-finite number")
    if isinstance(v, Decimal) and not v.is_finite():
        raise ValueError("non-finite number")
    return v

def score_backlog_item(item, now_ts):
    if not isinstance(item, dict):
        raise ValueError("item must be a dict")
    status = item.get("status")
    if not isinstance(status, str) or status not in (*BASE, "完成"):
        raise ValueError("invalid status")
    if status == "完成":
        _number(now_ts)
        return {"score": 0, "reasons": ["done"]}
    blocked = item.get("blocked", False)
    if not isinstance(blocked, bool):
        raise ValueError("blocked must be bool")
    now = _number(now_ts)
    patrol = item.get("patrol_ts")
    if patrol is not None:
        patrol = _number(patrol)
    score, reason = BASE[status]
    reasons = [reason]
    if patrol is not None:
        if patrol < now:
            score += 25
            reasons.append("patrol_overdue")
        elif patrol <= now + 86400:
            score += 10
            reasons.append("patrol_soon")
    if blocked:
        score += 5
        reasons.append("blocked")
    return {"score": score, "reasons": reasons}

# --- health_glue (MiniMax编码3路A) ---
ALARM_SEVERITY = {"fresh": 0, "warn": 1, "unknown": 1, "critical": 2}

QUOTA_SEVERITY = {"fresh": 0, "stale": 1, "unknown": 1, "expired": 2}

OVERALL = {0: "ok", 1: "warn", 2: "critical"}

def health_summary(alarm_age, quota_age):
    alarm = classify_alarm_age(alarm_age)["level"]
    quota = freshness(quota_age)
    severity = max(ALARM_SEVERITY[alarm], QUOTA_SEVERITY[quota])
    return {"alarm": alarm, "quota": quota, "overall": OVERALL[severity]}


# --- receipt_glue (MiniMax编码3路B) ---
def receipt_verdict(doc, task_id, seat):
    errors = list(check_receipt(doc, task_id, seat))
    if isinstance(doc, dict) and isinstance(doc.get("evidence"), str):
        errors.extend("path:" + error for error in check_evidence_path(doc["evidence"]))
    errors = list(dict.fromkeys(errors))
    return {"ok": not errors, "errors": errors}


# --- queue_glue (DeepSeek编码3路A) ---
def queue_plan(dispatchable, nominal, running, items, now_ts, target=4):
    if not isinstance(items, list):
        raise ValueError("items must be a list")
    reserve = reserve_status(dispatchable, nominal, running, target=target)
    ranked = [
        {"item": it, "score": s["score"], "reasons": s["reasons"]}
        for it in items
        for s in [score_backlog_item(it, now_ts)]
    ]
    ranked.sort(key=lambda row: row["score"], reverse=True)
    return {"reserve": reserve, "ranked": ranked, "need": reserve["gap"]}

