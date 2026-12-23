"""Read-only response projections. No ledger, scheduler or provider access."""


def status(root, goal, goal_id, steps, plan_snapshot, now):
    states = {s["state"] for s in steps}
    if root["state"] in ("completed", "cancelled", "failed", "paused"):
        phase = "user_accepted" if root["state"] == "completed" and goal.get("acceptanceEvidence") else root["state"]
    elif states == {"accepted"}:
        phase = "waiting_user_acceptance"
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
