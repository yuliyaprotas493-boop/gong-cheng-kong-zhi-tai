"""Canonical organization contract and local roster reconciliation.

Reconciliation is deliberately local: it never starts a model, changes a host
conversation, or claims that an unbound seat is online. Model credentials
remain in the host's secure store; bindings contain opaque source IDs only.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import fcntl
from pathlib import Path

VERSION = 1
# Stable IDs are independent of display name, platform, model and session.
GROUPS = (
    ("muse", "Muse", 1, ("strategy", "delegate", "coordinate")),
    ("prince", "太子", 1, ("communicate", "triage")),
    ("zhongshu", "中书", 2, ("plan", "decompose")),
    ("menxia", "门下", 1, ("review", "reject")),
    ("shangshu", "尚书", 1, ("dispatch", "patrol", "coordinate")),
    ("li_personnel", "吏部", 1, ("roster", "skills")),
    ("hu", "户部", 1, ("budget", "quota")),
    ("li_ritual", "礼部", 1, ("document", "communicate")),
    ("bing", "兵部", 2, ("implement", "research")),
    ("xing", "刑部", 1, ("verify", "compliance", "risk_report")),
    ("gong", "工部", 2, ("implement", "build", "deploy", "operations_report")),
)
SEATS = {f"{key}.{i}": (label, actions) for key, label, count, actions in GROUPS
         for i in range(1, count + 1)}


def _string(value):
    return isinstance(value, str) and bool(value.strip())


def validate_bindings(bindings):
    """Ordered primary and fallback routes; effort labels are provider-native."""
    if not isinstance(bindings, list):
        raise ValueError("bindings must be a list")
    seen = set()
    for b in bindings:
        keys = {"sourceId", "platform", "model", "minEffort", "maxEffort"}
        if not isinstance(b, dict) or set(b) != keys or not all(_string(b[k]) for k in keys):
            raise ValueError("invalid binding: source/platform/model/effort bounds required")
        identity = (b["sourceId"], b["platform"], b["model"])
        if identity in seen:
            raise ValueError("duplicate model route")
        seen.add(identity)
    return bindings


def reconcile(raw):
    """Add missing seats; reject unknown seats/future schemas without data loss."""
    if not isinstance(raw, dict) or raw.get("version") != VERSION:
        raise ValueError("unsupported organization schema; explicit migration required")
    old = raw.get("seats")
    if not isinstance(old, dict) or set(old) - SEATS.keys():
        raise ValueError("unknown seat or invalid roster; resolve before proceeding")
    seats = {}
    for sid, (label, actions) in SEATS.items():
        existing = old.get(sid, {})
        if not isinstance(existing, dict):
            raise ValueError("invalid seat record")
        profile = existing.get("profileRef", sid)
        name = existing.get("displayName", f"{label}·{sid.rsplit('.', 1)[1]}")
        if not _string(name) or not _string(profile):
            raise ValueError("invalid seat profile")
        seats[sid] = {**existing, "id": sid, "role": label,
                      "actions": list(actions), "displayName": name,
                      "profileRef": profile,
                      "bindings": validate_bindings(existing.get("bindings", []))}
    return {**raw, "version": VERSION, "seats": seats}


def backup_before_upgrade(root, raw, new):
    """Keep the original bytes once, under the organization lock."""
    if json.loads(raw) == new:
        return
    target = root / ("organization.before-" + hashlib.sha256(raw).hexdigest() + ".json")
    if target.is_symlink():
        raise ValueError("unsafe backup path")
    if target.exists():
        if target.read_bytes() != raw:
            raise ValueError("invalid organization backup")
        return
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".backup-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_or_initialize(data_dir):
    """Locked atomic reconciliation. Malformed existing data is never overwritten."""
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "organization.json"
    fd = os.open(root / ".organization.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink():
            raise ValueError("unsafe organization path")
        raw = path.read_bytes() if path.exists() else None
        old = json.loads(raw) if raw is not None else {"version": VERSION, "seats": {}}
        new = reconcile(old)
        if raw is not None and old != new:
            backup_before_upgrade(root, raw, new)
        if raw is None or old != new:
            fd, temp = tempfile.mkstemp(dir=root, prefix=".organization-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(new, stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, path)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        return new


def permits(seat_id, action, *, author_seat=None):
    """Role policy check; caller must authenticate the actor and enforce this result."""
    if seat_id not in SEATS or action not in SEATS[seat_id][1]:
        return False
    if action in {"review", "reject", "verify", "compliance"}:
        return bool(author_seat) and author_seat != seat_id
    return True


def select_binding(bindings, inventory, *, blocked_pools=(), required=(), allow_paid=False):
    """Select from an ordered authorized chain against caller-verified inventory.

    Inventory is supplied by the execution adapter, not a proof of connectivity
    by itself. No model is invoked here. Each adapter must order native effort
    levels from lowest to highest; unknown availability or cost fails closed.
    """
    for binding in validate_bindings(bindings):
        matches = [m for m in inventory if all(m.get(k) == binding[k] for k in ("sourceId", "platform", "model"))]
        if len(matches) != 1:
            continue
        m = matches[0]
        if (m.get("status") != "ready" or not _string(m.get("quotaPool"))
                or m["quotaPool"] in blocked_pools
                or m.get("paid") not in (True, False)
                or (m["paid"] and not allow_paid)
                or not set(required) <= set(m.get("capabilities") or [])):
            continue
        levels = m.get("effortLevels")
        if not isinstance(levels, list) or not all(_string(x) for x in levels) or len(set(levels)) != len(levels):
            continue
        if binding["minEffort"] not in levels or binding["maxEffort"] not in levels:
            continue
        lo, hi = levels.index(binding["minEffort"]), levels.index(binding["maxEffort"])
        if lo <= hi:
            return {**binding, "quotaPool": m["quotaPool"], "allowedEfforts": levels[lo:hi+1]}
    return None


def public_roster(registry):
    """Only public organization data; configured does not mean connected."""
    seats = [{"id": sid, "role": v["role"], "displayName": v["displayName"],
              "actions": v["actions"], "bindingCount": len(v["bindings"]),
              "status": "unverified" if v["bindings"] else "unbound"}
             for sid, v in registry["seats"].items()]
    return {"version": VERSION, "seatCount": len(seats), "seats": seats,
            "readyCount": 0, "verified": False}
