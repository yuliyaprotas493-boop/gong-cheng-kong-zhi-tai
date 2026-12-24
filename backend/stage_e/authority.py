"""Stage E · D 阶段权威控制闸门：Stage E 的后续派发与模型调用受 D 权威目标状态约束。

- 绑定：Stage E 工作区可绑定一个 D 阶段权威目标（goal_web 配置中登记的 goal id）。绑定记录落在工作区 meta.authority。
- 读取：每次派发下一执行单元、每次追加模型调用（界面纠错、失败自修复）之前，直接读取 D 权威账本
  （ChannelTasks 存储中的目标根任务 state 与 goalContract.planRevision / planHistory），不另建第二套控制状态。
- 暂停：D 根任务 state 为 paused / cancelled / failed，或绑定的授权摘要已变化、目标已不在登记中时，
  E 不再派发任何后续单元或模型调用，状态如实标为 paused_by_authority。
- 改口：D 侧计划修订（planRevision 增加）会被 E 读取，记录权威版本引用（planRevision、digest、修订证据），
  并进入后续执行上下文；修订后尚未开始的交付单元若是模型生成内容，会在修订约束下重新生成。
- 读取失败按 fail-closed 处理：无法确认权威状态时不继续派发。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
for p in (BACKEND / "orca", BACKEND / "channels"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

BLOCKING_STATES = ("paused", "cancelled", "failed", "completed")


def _config(path: str) -> dict:
    return json.loads(Path(path).read_text("utf-8"))


def bind(wb, gid: str, d_goal_id: str, config_path: str) -> dict:
    cfg = _config(config_path)
    row = next((r for r in cfg.get("goals", []) if r.get("id") == d_goal_id), None)
    if row is None:
        raise ValueError("D 权威目标未在 goal_web 配置中登记: " + str(d_goal_id))
    snap = read_authority(d_goal_id, config_path)
    if not snap.get("ok"):
        raise ValueError("无法读取 D 权威目标状态: " + str(snap.get("error")))
    m = wb.meta(gid)
    m["authority"] = {"dGoalId": d_goal_id, "configPath": str(config_path), "boundAt": int(time.time()),
                      "authorizationDigest": row.get("authorizationDigest"),
                      "boundPlanRevision": snap["planRevision"], "boundDigest": snap["digest"],
                      "revisions": [], "checks": []}
    wb.save(m)
    wb.event(gid, "authority_bound", dGoalId=d_goal_id, planRevision=snap["planRevision"], state=snap["state"])
    return snap


def read_authority(d_goal_id: str, config_path: str) -> dict:
    try:
        cfg = _config(config_path)
        row = next((r for r in cfg.get("goals", []) if r.get("id") == d_goal_id), None)
        if row is None:
            return {"ok": True, "state": "unenrolled", "planRevision": None, "digest": None, "history": []}
        import channel_tasks
        store = channel_tasks.ChannelTasks(Path(cfg["db"]))
        root = store.get_task(d_goal_id)
        goal = root.get("goalContract") or {}
        contract = goal.get("contract") or {}
        import mobile_goal as mobile
        digest_now = mobile.wake.authorization_digest(Path(cfg["db"]), root)
        state = root.get("state")
        if row.get("authorizationDigest") != digest_now:
            state = "authorization_changed"
        hist = [{"planRevision": h.get("planRevision"), "evidence": str(h.get("evidence", ""))[:500], "at": h.get("at")}
                for h in goal.get("planHistory", []) if isinstance(h, dict)]
        return {"ok": True, "state": state, "revision": root.get("revision"),
                "planRevision": goal.get("planRevision", 1), "digest": goal.get("digest"),
                "objective": contract.get("objective"), "boundaries": contract.get("boundaries"),
                "acceptance": contract.get("acceptance"),
                "steps": [{"key": s.get("key"), "instruction": str(s.get("instruction", ""))[:500]}
                          for s in contract.get("steps", []) if isinstance(s, dict)],
                "history": hist}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": type(e).__name__ + ": " + str(e)[:200]}


def gate(wb, m: dict, where: str) -> dict:
    """返回 {"allowed": bool, "reason": str|None, "snapshot": {...}}；并把权威版本变化记入 meta。"""
    a = m.get("authority")
    if not a:
        return {"allowed": True, "reason": None, "bound": False}
    snap = read_authority(a["dGoalId"], a["configPath"])
    rec = {"at": int(time.time()), "where": where, "state": snap.get("state"), "planRevision": snap.get("planRevision")}
    if not snap.get("ok"):
        rec["allowed"] = False
        a.setdefault("checks", []).append(rec)
        return {"allowed": False, "reason": "authority_unreadable: " + str(snap.get("error")), "snapshot": snap}
    blocked = snap["state"] in BLOCKING_STATES or snap["state"] in ("unenrolled", "authorization_changed")
    rec["allowed"] = not blocked
    a.setdefault("checks", []).append(rec)
    a["checks"] = a["checks"][-50:]
    if snap.get("planRevision") and a.get("boundPlanRevision") and snap["planRevision"] > max(
            [a["boundPlanRevision"]] + [r["planRevision"] for r in a.get("revisions", [])]):
        new = [h for h in snap["history"] if (h.get("planRevision") or 0) >= a["boundPlanRevision"]]
        rev = {"planRevision": snap["planRevision"], "digest": snap["digest"], "at": int(time.time()),
               "evidence": [h["evidence"] for h in new], "objective": snap.get("objective"),
               "boundaries": snap.get("boundaries"), "acceptance": snap.get("acceptance"), "steps": snap.get("steps"),
               "seenAt": where, "appliedToPendingUnits": []}
        a.setdefault("revisions", []).append(rev)
        m["authorityRevisions"] = len(a["revisions"])
        wb.event(m["goalId"], "authority_revision_observed", dGoalId=a["dGoalId"], planRevision=snap["planRevision"],
                 digest=snap["digest"])
    return {"allowed": not blocked, "reason": ("d_authority_" + str(snap["state"])) if blocked else None,
            "snapshot": snap}


def revision_context(m: dict) -> list[dict]:
    a = m.get("authority") or {}
    return [{"planRevision": r["planRevision"], "digest": r["digest"], "evidence": r["evidence"],
             "objective": r.get("objective"), "boundaries": r.get("boundaries"), "acceptance": r.get("acceptance"),
             "steps": r.get("steps")} for r in a.get("revisions", [])]
