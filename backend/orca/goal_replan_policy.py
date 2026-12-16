"""Opt-in, bounded automatic revision proposals for a verified broken DAG.

Never infer authority from a timeout, resource wait, failed review or pause.
Only the existing planner may generate a proposal; applying it is separate.
"""
import time

REASON = "Verified unattempted cancelled dependency blocks the remaining goal steps; propose a replacement plan without reactivating cancelled work."


def due(store, root, goal, children, limit, gc, *, pending=False, now=None):
    if type(limit) is not int or not 1 <= limit <= 3:
        return False
    if root["state"] not in ("queued", "waiting") or (time.time() if now is None else now) >= goal["contract"]["expiresAt"]:
        return False
    if goal["dispatchCount"] >= goal["contract"]["maxDispatches"]:
        return False
    store._require_unblocked_ancestry(root)
    if gc.digest(store.get_channel(root["channel_id"])["instructions"]) != goal["channelBriefDigest"]:
        return False
    records = store._data.get("goalReplanning", {})
    key = root["id"] + ":" + str(goal.get("planRevision", 1))
    used = sum(r.get("goalId") == root["id"] for r in records.values())
    if pending:
        if key not in records or used > limit or records[key].get("replanContext", {}).get("reason") != REASON:
            return False
    elif key in records or used >= limit:
        return False
    cancelled, queued, accepted = set(), set(), set()
    plans = {s["key"]: s for s in goal["contract"]["steps"]}
    ids = goal["stepIds"]
    for task in children:
        step = task["goalStep"]
        plan = plans[step["key"]]
        tid = task["id"]
        if (ids[step["key"]] != tid or task["root"] != root["id"] or task["parent"] != root["id"]
                or task["owner"] != plan["seat"] or task["instruction"] != plan["instruction"]
                or step["goalVersion"] != goal["version"] or step["action"] != plan["action"]
                or step["effort"] != plan["effort"] or step["dependencyIds"] != [ids[k] for k in plan["dependsOn"]]
                or store._open_attention_for(tid)):
            return False
        if gc.accepted(task):
            accepted.add(tid)
        elif task["state"] in ("queued", "cancelled") and not task.get("textExecution") and not task.get("textAttemptHistory"):
            (cancelled if task["state"] == "cancelled" else queued).add(tid)
        else:
            return False
    if not cancelled or not queued or store._decision_pending(root["id"]):
        return False
    # Every remaining step must be blocked by a verified cancellation, not
    # merely waiting for ordinary work. Traverse the actual authorized DAG.
    blocked = set(cancelled)
    while True:
        new = {t["id"] for t in children if t["id"] in queued and blocked.intersection(t["goalStep"]["dependencyIds"])}
        if new <= blocked:
            break
        blocked |= new
    return queued <= blocked
