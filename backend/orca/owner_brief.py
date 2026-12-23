"""Private projection for the authenticated goal owner. Never sent on SSE."""
import fcntl
import json
import time
from pathlib import Path

import goal_response
import model_resources as mr
import owner_memory

_PHASE = {"waiting_user_acceptance": "各步骤已完成，等待你验收。", "ready": "有步骤可推进，等待调度。",
          "paused": "已暂停。", "cancelled": "已取消。", "deadline_reached": "授权已到期。",
          "blocked": "尚有前置条件未满足。", "user_accepted": "你已验收。",
          "failed": "执行失败，等待处理。"}
_WAIT = {"review_required": "等待独立复核。", "resource_backoff": "资源暂不可用，等待重试。",
         "approval_or_ancestor": "等待批准或前置任务完成。", "ready_recover": "等待核对上次调用回执。"}


def _locked(path):
    with path.open("rb") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def activity(directory, children):
    """Count a local call only with both a send marker and a live holder."""
    seats, active, released = set(), set(), set()
    try:
        for task in children:
            run = task.get("textExecution") or {}
            for call in (run, run.get("autoReview") or {}):
                invocation = call.get("invocation")
                if not invocation:
                    continue
                if not mr.identifier(invocation):
                    return None
                path = directory / "resource-receipts" / (invocation + ".json")
                if path.stat().st_size > 1024 * 1024:
                    return None
                rec = json.loads(path.read_text())
                if rec["invocation"] != invocation or rec["seat"] not in mr.org.SEATS:
                    return None
                worker = rec.get("departmentWorker")
                if rec["state"] == "in_flight":
                    if not _locked(path.with_suffix(".lock")):
                        return None
                    seats.add(rec["seat"])
                    if worker:
                        active.add(worker)
                elif worker and rec["state"] == "completed" and mr.identifier(worker):
                    if not _locked(directory / "agent-capacity" / ("agent-" + worker + ".lock")):
                        released.add(worker)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return dict(seats=sorted(seats), workers=len(active), released=len(released-active), remoteStopped=False)


def project(config, row, loaded, sync):
    root, goal, children = loaded
    contract = goal["contract"]
    status = sync["status"]
    states = {s for values in status["departments"].values() for s in values}
    waiting = _PHASE.get(status["phase"]) or " ".join(msg for k, msg in _WAIT.items() if k in states)
    if "reconciliation_required" in states:
        waiting = "有调用结果待核对。请先确认原回执和账目。"
    elif "requires_recheck" in states:
        waiting = "有步骤引用了接收方无权查看的资料，请核对资料范围。"
    decisions = ["已登记自动复核。" if row["autoReview"] else "复核由人工确认。"]
    if "delegation" in row:
        from delegated_goal import live
        if not live(config, row, root):
            waiting = "委托已暂停、失效或发生变化，等待重新核对。"
        else:
            decisions.append("已按委托登记当前文本方案。")
            limit = row["delegation"].get("repairLimit", 0)
            if limit:
                used = sum(len(t.get("textAttemptHistory", ())) for t in children)
                decisions.append(f"独审驳回后可自动返工，整份委托已用 {used}/{limit} 次。")
            else:
                decisions.append("未授权自动返工。")
    result = dict(original=contract["originalInput"], decisions=decisions, waiting=waiting,
                  memories=owner_memory.list_items(config["db"], root["id"]))
    if "delegation" in row and live(config, row, root):
        from decision_host import project as rooms
        projection = rooms(config["db"], row, result, contract["steps"],
                           config_path=goal["delegationBinding"]["config"])
        if projection:
            result["rooms"] = projection
            from c_decision import project as cognition
            thought = cognition(config, row, rooms=projection, memories=result["memories"])
            if thought:
                result["thought"] = thought
        if status.get("verified") is False:
            result["waiting"] = "逐项交付证据未通过，等待重新核对。"
    if status["phase"] == "user_accepted" and status.get("verified") is False:
        result["waiting"] = "你已验收，当前证据需重新核对。"
    current = activity(Path(config["dataDir"]), children)
    if current is not None:
        result["activity"] = current
    usage = status.get("budget") or {}
    if "unit" in usage and "capMicros" in usage:
        result["spend"] = dict(unit=usage["unit"], capMicros=usage["capMicros"],
                               actualMicros=usage.get("spentMicros") if usage.get("pendingCount") == 0 else None)
    from autonomy_view import project as direction
    result["direction"] = direction(config, row, loaded=loaded, status=status)
    pending = sync["inbox"]["items"]
    now = time.time()
    blocker = goal_response.resume_blocker(root, children, contract["expiresAt"], now, pending)
    if blocker and status["phase"] not in ("cancelled", "user_accepted", "failed"):
        result["waiting"] = blocker
        result["direction"].update(blocker=blocker, next="核对暂停原因", estimateSec=None)
    result["canResume"] = root["state"] == "paused" and not blocker
    result["canReplan"] = ("intentOwner" not in goal and "delegation" not in row and "engineering" not in row
                           and root["state"] in ("queued", "waiting") and now < contract["expiresAt"] and not blocker)
    for item in pending:
        item["expiresAt"] = contract["expiresAt"]
        item["reason"] = "目标授权范围：" + contract["boundaries"]
        if item["type"] == "approval":
            item["recommendation"] = "先逐项核对授权范围，有疑问请暂缓决定。"
            item["consequence"] = "同意将批准全部事项。拒绝会关闭申请并暂停相关任务，继续执行需重新授权。"
        else:
            item["recommendation"] = "请按原始要求答复，避免扩大授权范围。"
            item["consequence"] = "答复会写入该任务的记录。"
    return result
