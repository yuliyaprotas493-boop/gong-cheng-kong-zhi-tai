"""Exact compatibility for pre-originKind task generations.

Never infer a manual grant from a missing overlay. Pre-upgrade custom graphs
hashed an organization deadline, even when used from an otherwise manual tick.
Only wakeup can attest that its automatic graph used the contract deadline.
"""
from pathlib import Path
import time

import dispatch_fence as fence

_ERROR = "legacy dispatch scope requires review"


class _Enrollment(list):
    """Carries a verified original wakeup scope through per-step deadline guards."""


def legacy(goal):
    return "originKind" not in goal and "organizationPolicy" not in goal


def enroll(guard, current, row, root):
    """Called by the live wakeup check, before both dispatch and commit."""
    if not legacy(root["goalContract"]):
        return True
    selected = next((r for r in current["goals"] if r["id"] == root["id"]), None)
    if selected != row:
        return False
    guard.receipt_scope = _Enrollment([row, {k: v for k, v in current.items() if k != "goals"}])
    return True


def executions(tasks):
    for task in tasks:
        if task.get("textExecution"):
            yield task["textExecution"]
        for old in task.get("textAttemptHistory", []):
            yield old["execution"]


def _verify(directory, goal, tasks, scope):
    import resource_config as cfg
    import model_resources as mr
    from task_text import scope_of
    directory = Path(directory).resolve()
    if time.time() >= goal["contract"]["expiresAt"]:
        raise ValueError(_ERROR)
    expected = None
    for run in executions(tasks):
        # Some callers already hold the resource lock. The actual claim and
        # receipt commit still go through the normal locked generation fence.
        if expected is None:
            sources, registry, _ = cfg.read_locked(directory, mr)
            expected = fence.generation_for_scope(directory, cfg.revision(sources, registry), scope)
        for record in (run, run.get("autoReview")):
            if record is not None and (record.get("dispatchGeneration") != expected
                                       or record.get("scope") != scope_of(directory)):
                raise ValueError(_ERROR)
    if goal.get("dispatchCount", 0) and expected is None:
        raise ValueError(_ERROR)


def _scope(guard, goal, organized):
    deadline = goal["contract"]["expiresAt"]
    if guard is None:
        if organized:
            raise ValueError(_ERROR)
        return "manual"
    scope = getattr(guard, "receipt_scope", None)
    if organized:
        if getattr(guard, "organization_claim", False):
            if not isinstance(scope, list) or scope[1:] != ["organization", deadline]:
                raise ValueError(_ERROR)
            scope = scope[0]
    if type(scope) is not _Enrollment or scope[1].get("organization", False) is not organized:
        raise ValueError(_ERROR)
    return [scope, "organization", deadline] if organized else scope


def verify_tick(directory, goal, tasks, guard, organized):
    if legacy(goal):
        _verify(directory, goal, tasks, _scope(guard, goal, organized))


def require_access(store, directory, goal, guard):
    """Direct run, review and finalize do not necessarily pass through tick."""
    if not legacy(goal):
        return
    from channel_tasks import BlockedError
    try:
        tasks = (store.get_task(tid) for tid in goal["stepIds"].values())
        verify_tick(directory, goal, tasks, guard, getattr(guard, "organization_claim", False))
    except (OSError, TypeError, ValueError, AttributeError, KeyError):
        raise BlockedError(_ERROR) from None


def handoff(db, root, row):
    goal = root["goalContract"]
    if not legacy(goal):
        return
    from channel_tasks import ChannelTasks
    import goal_wakeup
    try:
        store = ChannelTasks.goal_view(db, root["id"])
        tasks = [store.get_task(tid) for tid in goal["stepIds"].values()]
        if not goal["dispatchCount"] and not any(executions(tasks)):
            return
        if not row:
            # Manual handoff has no attested original resource directory.
            raise ValueError(_ERROR)
        cfg = goal_wakeup.read_config(goal["delegationBinding"]["config"])
        if row not in cfg["goals"]:
            raise ValueError(_ERROR)
        scope = [row, {k: v for k, v in cfg.items() if k != "goals"}]
        if cfg.get("organization"):
            scope = [scope, "organization", goal["contract"]["expiresAt"]]
        _verify(cfg["dataDir"], goal, tasks, scope)
    except (OSError, TypeError, ValueError, AttributeError, KeyError):
        raise PermissionError(_ERROR) from None
