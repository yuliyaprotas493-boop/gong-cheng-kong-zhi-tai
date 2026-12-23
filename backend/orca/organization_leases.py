"""Nonblocking resource admission within the host's existing per-goal lock."""
from contextlib import ExitStack
import fcntl
import hashlib
import os
from pathlib import Path
import time


def _acquire(stack, directory, group):
    """Share reads, exclude writes. Roll back a partial claim on contention."""
    resources = set(group.reads) | set(group.writes)
    if not resources:
        return True
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as claim:
        for name in sorted(resources):
            digest = hashlib.sha256(name.encode()).hexdigest()
            fd = os.open(directory / digest, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            claim.callback(os.close, fd)
            mode = fcntl.LOCK_EX if name in group.writes else fcntl.LOCK_SH
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
        stack.enter_context(claim.pop_all())
        return True


def _guard(original, deadline):
    def valid():
        return time.time() < deadline and (original is None or original() is True)

    def locked():
        check = getattr(original, "locked_check", original)
        return time.time() < deadline and (check is None or check() is True)

    import dispatch_fence
    if dispatch_fence.shares_store(original) and getattr(original, "locked_check", None) is None:
        def check(store):
            return time.time() < deadline and dispatch_fence.granted(original, store)
        dispatch_fence.bind_store_check(valid, check)
        dispatch_fence.bind_store_check(locked, check)
    valid.locked_check = locked
    valid.enrollment_lock = getattr(original, "enrollment_lock", None)
    scope = getattr(original, "receipt_scope", "guarded") if original else "manual"
    valid.receipt_scope = [scope, "organization", deadline]
    return valid


def claim(stack, graph, data_dir, loaded, view, limit, *, auto_review=False, repair_limit=0, manual=False):
    """One immutable wave under the goal lock; new dependencies wait for next sweep."""
    _, goal, tasks = loaded
    if graph.contract != goal["contract"]:
        raise ValueError("stale organization graph")
    states = {s["key"]: s["state"] for s in view["steps"]}
    # Every new review or repair must share the original step's file leases,
    # ancestor widths and deadline. Local recovery/finalization sends nothing.
    if auto_review:
        import goal_review
        for task in tasks:
            key = task["goalStep"]["key"]
            if states[key] == "review_required" and goal_review.due(task):
                states[key] = "ready"
        for entry in view["steps"]:
            if entry["repairEligible"] and entry["repairCount"] < repair_limit:
                states[entry["key"]] = "ready"
    for task in tasks:
        if task.get("manualRepairAwaitingDispatch") and not manual:
            states[task["goalStep"]["key"]] = "manual_wait"
    active = {t["goalStep"]["key"] for t in tasks if t["state"] == "running"}
    paths = graph._paths()
    # Recovery and finalization need no new dispatch slot. They still adopt
    # evidence, so they must retain the original, unexpired deadline fence.
    now = time.time()
    deadlines = {entry["id"]: paths[entry["key"]][0].deadline for entry in view["steps"]
                 if entry["state"] in ("ready_recover", "ready_finalize")
                 and now < paths[entry["key"]][0].deadline}
    directory = Path(data_dir) / "organization-leases"
    for key in graph.ready(states, now=time.time(), active=active, limit=limit):
        group = paths[key][0]
        if _acquire(stack, directory, group):
            deadlines[goal["stepIds"][key]] = group.deadline
    return deadlines


def task_guard(guard, deadlines, task):
    if deadlines and task["id"] in deadlines:
        return _guard(guard, deadlines[task["id"]])
    return guard


def shared_guard(guard, deadlines):
    # A shared dispatch wave can only validate one fence. Mixed deadlines
    # require individual preflight and commit, including for elastic reviews.
    if not deadlines:
        return guard
    values = set(deadlines.values())
    if len(values) != 1:
        return None
    return _guard(guard, values.pop())
