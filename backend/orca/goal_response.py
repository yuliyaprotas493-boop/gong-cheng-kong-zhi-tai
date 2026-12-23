"""Read-only response projections. No ledger, scheduler or provider access."""


def status(root, goal, goal_id, steps, plan_snapshot, now):
    states = {s["state"] for s in steps}
    if root["state"] in ("completed", "cancelled", "failed", "paused"):
        phase = "user_accepted" if root["state"] == "completed" and goal.get("acceptanceEvidence") else root["state"]
    elif states == {"accepted"}:
        phase = "deadline_reached" if now >= goal["contract"]["expiresAt"] else "waiting_user_acceptance"
    elif states & {"ready", "ready_finalize", "ready_recover"}:
        phase = "ready"
    elif now >= goal["contract"]["expiresAt"]:
        phase = "deadline_reached"
    elif states & {"review_required", "resource_backoff", "approval_or_ancestor"}:
        phase = "waiting"
    else:
        phase = "blocked"
    return {"schema": "console-goal-status/v1", "goalId": goal_id, "goalVersion": goal["version"],
            "revision": root["revision"], "planRevision": goal.get("planRevision", 1),
            "planSnapshot": plan_snapshot, "retiredStepCount": len(goal.get("retiredStepIds", [])), "phase": phase, "expiresAt": goal["contract"]["expiresAt"],
            "dispatchCount": goal["dispatchCount"], "maxDispatches": goal["contract"]["maxDispatches"],
            "steps": steps, "remoteStopVerified": False, "billingVerified": False}


def resume_blocker(root, children, expires, now, pending):
    if any(t["state"] == "paused" and t.get("error") == "approval rejected" for t in (root, *children)):
        return "审批已拒绝，相关任务已暂停。若仍需执行，请核对范围并重新授权新目标。"
    if root["state"] != "paused":
        return None
    if now >= expires:
        return "授权已到期，请重新授权新目标。"
    if pending:
        return "已暂停，请先到待办处理未决事项。"
    if any(t["state"] not in ("completed", "queued", "cancelled") for t in children):
        return "已暂停，请先核对受阻的步骤，当前不能恢复执行。"
    return None


def detail_step(task, label, state, handoff, repair, receipt, positions):
    execution = task.get("textExecution") or {}
    pending = execution.get("status") == "review_required"
    step = task["goalStep"]
    return dict(key=step["key"], label=label, text=task["instruction"], state=state,
                repairs=len(task.get("textAttemptHistory", [])),
                review=(execution.get("autoReview") or {}).get("status"),
                handoffEligible=bool(handoff), handoffTaskRevision=task["revision"] if handoff else None,
                handoffSeats=handoff, manualRepairEligible=repair,
                manualRepairRevision=task["revision"] if repair else None,
                manualRepairPending=task.get("manualRepairAwaitingDispatch") is True,
                reviewPending=pending, reviewRevision=task["revision"] if pending else None,
                reviewDigest=execution.get("outputDigest") if pending else None,
                reviewReceipt=receipt, delivery=bool(task.get("engineeringDelivery")),
                deps=sorted({positions[key] for key in step["dependencyIds"] if key in positions}))


def plan_view(result, seats):
    if result.get("state") in ("mandate_ready", "advice_only"):
        return {k: result[k] for k in ("state", "digest", "mandate", "advice") if k in result}
    contract = result.get("contract", {})
    reference = contract.get("authorizationRef", "")
    if reference.startswith("github-issue-comment-"):
        source = "GitHub issue comment " + reference.removeprefix("github-issue-comment-")
    elif reference.startswith("linear-issue-comment-"):
        source = "Linear issue comment " + reference.removeprefix("linear-issue-comment-")
    elif reference.startswith("github-issue-update-"):
        source = "GitHub issue update #" + reference.removeprefix("github-issue-update-")
    elif reference.startswith("github-issue-"):
        source = "GitHub issue #" + reference.removeprefix("github-issue-")
    elif reference.startswith("linear-issue-update-"):
        source = "Linear issue update " + reference.removeprefix("linear-issue-update-")
    elif reference.startswith("linear-issue-"):
        source = "Linear issue " + reference.removeprefix("linear-issue-")
    elif reference.startswith("github-check-run-"):
        source = "GitHub check run #" + reference.removeprefix("github-check-run-")
    elif reference.startswith("github-pr-review-"):
        source = "GitHub PR review " + reference.removeprefix("github-pr-review-")
    elif reference.startswith("github-pr-comment-"):
        source = "GitHub PR line comment " + reference.removeprefix("github-pr-comment-")
    elif reference.startswith("schedule-"):
        source = "本机周期任务 " + reference.removeprefix("schedule-")[:16]
    else:
        source = None
    return dict(state=result["state"], digest=result.get("proposalDigest"),
                revision=result.get("planRevision"), title=contract.get("objective"),
                source=source,
                steps=[dict(label=seats[s["seat"]][0], text=s["instruction"],
                            dependencies=len(s["dependsOn"])) for s in contract.get("steps", [])])
