"""Private projection for the authenticated goal owner. Never sent on SSE."""
import fcntl
import json
from pathlib import Path

import model_resources as mr
import owner_memory
from task_snapshot import JsonSnapshot

_PHASE = {"waiting_user_acceptance": "各步骤已完成，等待你验收。", "ready": "有步骤可推进，等待调度。",
          "paused": "已暂停。", "cancelled": "已取消。", "deadline_reached": "授权已到期。",
          "blocked": "尚有前置条件未满足。", "user_accepted": "你已验收。",
          "failed": "执行失败，等待处理。"}
_WAIT = {"review_required": "等待独立复核。", "resource_backoff": "资源暂不可用，等待重试。",
         "approval_or_ancestor": "等待批准或前置任务完成。", "ready_recover": "等待核对上次调用回执。"}


def change(path, config, row, body):
    import mobile_goal
    correct = body["action"] == "memory-correct"
    if (set(body) != {"action", "id", "ref", "version"} | ({"text"} if correct else set())
            or correct and type(body["text"]) is not str):
        raise ValueError("invalid memory change")
    with mr.lock(JsonSnapshot(path).lock_path):
        current, _, _, _ = mobile_goal._access(path, row["id"], row["authorizationDigest"], readonly=True)
        if not mobile_goal.wake.enrollment_matches(current, config, row):
            raise ValueError("enrollment changed")
        owner_memory.change(config["db"], row["id"], body["ref"], body["version"], body.get("text"))
    return {"updated": True}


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
    decisions = ["已登记自动复核。" if row["autoReview"] else "复核由人工确认。"]
    if "delegation" in row:
        from delegated_goal import live
        if not live(config, row, root):
            waiting = "委托已暂停、失效或发生变化，等待重新核对。"
        else:
            decisions.append("已按委托登记当前文本方案。")
    result = dict(original=contract["originalInput"], decisions=decisions, waiting=waiting,
                  memories=owner_memory.list_items(config["db"], root["id"]))
    if "delegation" in row and live(config, row, root):
        from decision_host import project as rooms
        from delegated_goal import evidence
        projection = rooms(config["db"], row, result)
        if projection:
            result["rooms"] = projection
        if status["phase"] == "waiting_user_acceptance" and not evidence(config, row, root)["ready"]:
            status["phase"] = "blocked"
            result["waiting"] = "逐项交付证据未通过，等待重新核对。"
    current = activity(Path(config["dataDir"]), children)
    if current is not None:
        result["activity"] = current
    usage = status.get("budget") or {}
    if "unit" in usage and "capMicros" in usage:
        result["spend"] = dict(unit=usage["unit"], capMicros=usage["capMicros"],
                               actualMicros=usage.get("spentMicros") if usage.get("pendingCount") == 0 else None)
    for item in sync["inbox"]["items"]:
        item["expiresAt"] = contract["expiresAt"]
        item["consequence"] = ("批准后可继续处理，拒绝将退回该事项。" if item["type"] == "approval"
                               else "答复会写入该任务的记录。")
    return result
