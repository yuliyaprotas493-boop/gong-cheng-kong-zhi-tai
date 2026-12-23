"""Bounded automatic repair. The mandate covers the whole goal, across restarts."""
from contextlib import contextmanager
from pathlib import Path

from channel_tasks import BlockedError
from task_snapshot import JsonSnapshot


def _enrollment(goal, task):
    from delegated_goal import binding
    import goal_wakeup
    path = goal["delegationBinding"]["config"]
    config = goal_wakeup.read_config(path)
    row = next(r for r in config["goals"] if r["id"] == task["root"])
    rule = row["delegation"]
    if (binding(rule, path) != goal["delegationBinding"]
            or row["repairLimit"] != rule.get("repairLimit", 0)
            or str(Path(config["dataDir"]).resolve()) != rule["root"]
            or str(Path(config["db"]).resolve()) != rule["ledger"]):
        raise ValueError("delegation changed")
    return config, row


def dispatch_fundable(goal_contract, task, registry=None, index=None):
    """Recheck a queued repair using root["goalContract"] and the dispatch snapshot."""
    from repair_budget import fundable
    try:
        config, row = _enrollment(goal_contract, task)
        resources = (registry, index) if registry is not None else None
        return fundable(config, row, goal_contract, task, resources=resources)
    except (KeyError, ValueError, OSError, StopIteration):
        return False


def schedulable(store, goal, task, limit=None):
    from channels import goal_contract as gc
    if gc.repair_blocker(store, task, 3 if limit is None else limit) is not None:
        return False
    if "delegationBinding" not in goal:
        return True
    from repair_budget import fundable
    try:
        config, row = _enrollment(goal, task)
    except (KeyError, ValueError, OSError, StopIteration):
        return False
    return ((limit is None or limit == row["repairLimit"])
            and eligible(store, goal, task, row["repairLimit"])
            and fundable(config, row, goal, task))


def eligible(store, goal, task, limit):
    """Check the rejection and count attempts across the entire goal."""
    review = (task.get("textExecution") or {}).get("review") or {}
    if (review.get("method") != "model" or review.get("approved") is not False
            or (review.get("modelEvidence") or {}).get("decision") != "reject"):
        return False
    histories = [store.get_task(tid).get("textAttemptHistory", []) for tid in goal["stepIds"].values()]
    return (type(limit) is int and 1 <= limit <= 3 and all(type(h) is list for h in histories)
            and sum(map(len, histories)) < limit)


@contextmanager
def authorize(store, task, limit, guard):
    """Serialize the live grant and receipt recheck through the task ledger CAS."""
    import delegated_goal
    import goal_review
    import repair_evidence
    from repair_budget import fundable
    root = store.get_task(task["root"])
    goal = root["goalContract"]
    path = JsonSnapshot(goal["delegationBinding"]["config"]).lock_path
    if getattr(guard, "enrollment_lock", None) != path or not eligible(store, goal, task, limit):
        raise BlockedError("delegated plan has no repair authority")
    config = delegated_goal.goal_wakeup.read_config(goal["delegationBinding"]["config"])
    with goal_review.mr.lock(Path(config["dataDir"]) / ".organization.lock"), goal_review.mr.lock(path):
        current, row = delegated_goal.require_enrollment(store.path, root)
        if (config != current or row["repairLimit"] != limit
                or not repair_evidence.verify(current, row, root, pending=task["id"])
                or not fundable(current, row, goal, task) or guard() is not True):
            raise BlockedError("delegated repair not authorized or unfunded")
        yield
