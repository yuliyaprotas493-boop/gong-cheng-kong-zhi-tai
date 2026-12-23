"""Owner-only next action and measured serial model time. Never grants authority."""
import json
import math
import statistics
from pathlib import Path

import goal_runner as runner
import goal_wakeup as wake
from channel_tasks import ChannelTaskError, ChannelTasks
from delegated_goal import live


def _elapsed(directory, evidence):
    invocation = evidence["invocation"]
    if not runner.mr.identifier(invocation):
        raise ValueError
    path = Path(directory) / "resource-receipts" / (invocation + ".json")
    if path.stat().st_size > 1024 * 1024:
        raise ValueError
    receipt = json.loads(path.read_bytes())
    if (receipt["invocation"] != invocation or receipt["state"] != "completed"
            or runner.gc.digest(receipt) != evidence["receiptDigest"]):
        raise ValueError
    elapsed = receipt["attempts"][-1]["elapsedMs"]
    if type(elapsed) is not int or not 0 < elapsed <= 86400000:
        raise ValueError
    return elapsed


def _sample(directory, execution):
    try:
        review = execution["review"]["modelEvidence"]
        return _elapsed(directory, execution) + _elapsed(directory, review)
    except (OSError, TypeError, ValueError, KeyError, IndexError, RecursionError):
        return None


def _quota(config, goal, children):
    """Only report a wait when all potential construction routes agree."""
    import resource_config
    import spend_account
    directory = Path(config["dataDir"])
    contract = goal["contract"]
    scope = spend_account.scope(config["db"], contract)
    try:
        _, registry, index, _ = resource_config.snapshot(directory, runner.mr)
        reasons = set()
        for task in children:
            if task["state"] != "queued":
                continue
            allocation = spend_account.stages.task_allocation(scope, task)
            bindings = registry["seats"][task["owner"]]["bindings"]
            reason = runner.mr.goal_quota_wait(directory, index, bindings,
                                               runner.gc.allows_subscription(contract), allocation)
            if not reason:
                return None
            reasons.add(reason)
        return reasons.pop() if len(reasons) == 1 else None
    except (OSError, ValueError, TypeError, KeyError):
        return "unavailable"


def project(config, row, *, loaded=None, status=None):
    if loaded is None or status is None:
        from mobile_goal import _status
        store = ChannelTasks.goal_view(config["db"], row["id"])
        loaded = runner.load_goal(store, row["id"])
        status, _, _ = _status(config, row, store, loaded, True)
    root, goal, children = loaded
    phase = status["phase"]
    states = [s for group in status["departments"].values() for s in group]
    samples = []
    for task in reversed(children):
        if len(samples) == 8:
            break
        if task["state"] == "completed":
            value = _sample(config["dataDir"], task.get("textExecution"))
            if value:
                samples.append(value)
    completed = states.count("accepted")
    remaining = len(children) - completed
    budget = status.get("budget") or {}
    def view(action, blocker=None, proposal=None, *, estimate=False):
        seconds = None
        if estimate and len(samples) >= 2 and remaining > 0:
            seconds = math.ceil(statistics.median(samples) * remaining / 1000)
        return dict(next=action, blocker=blocker, proposal=proposal, estimateSec=seconds,
                    samples=len(samples), completed=completed, total=len(children))

    if phase == "cancelled":
        return view("已停止调度", "目标已取消")
    if phase == "paused":
        return view("核对未决事项后恢复", "目标已暂停")
    if phase == "deadline_reached":
        return view("重新确认范围与期限", "授权已过期", "按剩余步骤提交新目标，确认前不执行。")
    if phase == "failed":
        return view("检查失败步骤和原回执", "执行失败")
    if (status.get("verified") is False or "reconciliation_required" in states
            or budget.get("reconciliationRequired")):
        return view("核对原回执和账目", "证据尚未核实")
    if (root["id"] != row["id"] or wake.authorization_digest(config["db"], root) != row["authorizationDigest"]
            or not live(config, row, root, readonly=True)):
        return view("核对目标登记和委托范围", "授权已变更或失效")
    if phase in ("waiting_user_acceptance", "user_accepted"):
        successor = any(r.get("afterGoal") == row["id"] for r in config["goals"])
        return view("核对已登记的后续阶段" if successor else "查看已交付成果",
                    "等待你验收" if phase == "waiting_user_acceptance" else None,
                    None if successor else "若需继续，先确定下一阶段的目标、边界、预算和验收条件。")
    if "afterGoal" in row:
        from autonomy import released
        try:
            ready = released(config, row, readonly=True)
        except (OSError, ValueError, ChannelTaskError, KeyError, TypeError):
            ready = False
        if not ready:
            return view("等待上一阶段交付并复核", "上一阶段尚未通过核验")
    if "ready_recover" in states:
        return view("核对原调用回执", "结果待确认，不重复发送")
    if "ready_finalize" in states:
        return view("登记已通过复核的结果")
    if budget.get("availableMicros") == "0" or budget.get("state") == "unavailable":
        return view("核对额度和在途占用", "可用额度不足或无法确认")
    if "goal_dispatch_limit" in states and "ready" not in states and "review_required" not in states:
        return view("核对剩余工作与派发上限", "已达到授权派发次数", "重新确定剩余工作可用的派发次数，确认前不追加。")
    if "ready" in states:
        if any(t.get("manualRepairAwaitingDispatch") for t in children):
            return view("确认返工后再派发", "待手动派发")
        if "elastic" not in config and "review_required" not in states:
            reason = _quota(config, goal, children)
            if reason in ("budget_exhausted", "budget_unavailable", "budget_unpriced"):
                return view("核对单次报价与在途占用", "可用预算不足或无法确认")
            if reason:
                return view("核对已授权模型与额度", "暂无可确认的调用资源")
        return view("调度已满足依赖的步骤", estimate=row["autoReview"])
    if "review_required" in states:
        markers = {((t.get("textExecution") or {}).get("autoReview") or {}).get("status")
                   for t in children if (t.get("textExecution") or {}).get("status") == "review_required"}
        if markers & {"claimed", "reconciliation_required"}:
            return view("核对独立复核的原回执", "复核结果待确认，不重复发送")
        if "resource_waiting" in markers:
            return view("资源恢复后再复核", "复核资源暂不可用")
        if not row["autoReview"]:
            return view("提交独立复核", "等待人工复核")
        return view("核对独立复核进度和回执", estimate=True)
    if "resource_backoff" in states:
        return view("资源恢复后再调度", "资源暂不可用")
    if "requires_recheck" in states:
        return view("核对资料可见范围", "接收方权限不足")
    if "paused" in states:
        return view("核对返工授权和剩余次数", "步骤已暂停")
    return view("核对审批、依赖与交付证据", "尚未满足推进条件")
