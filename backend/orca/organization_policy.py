"""Persist the host's custom constraints with the authoritative goal, before dispatch."""
from contextlib import nullcontext
from dataclasses import asdict
import json
from pathlib import Path
import time


def parse(raw):
    from organization_graph import Group, _check
    if type(raw) is not list or not 1 <= len(raw) <= 100:
        raise ValueError("invalid organization groups")
    groups = []
    for item in raw:
        if type(item) is not dict:
            raise ValueError("invalid organization group")
        row = item.copy()
        for key in ("steps", "capabilities", "reads", "writes"):
            if key in row:
                if type(row[key]) is not list:
                    raise ValueError("invalid group members")
                row[key] = tuple(row[key])
        try:
            group = Group(**row)
            _check(group, {"expiresAt": group.deadline}, 0)
            groups.append(group)
        except TypeError:
            raise ValueError("invalid organization fields") from None
    return groups


def _previous(goal):
    from organization_graph import compile_graph, gc
    policy = goal["organizationPolicy"]
    contract = goal["contract"]
    if goal["digest"] != policy["digest"]:
        history = next((v for v in goal.get("planHistory", []) if v["digest"] == policy["digest"]), None)
        if not history:
            raise ValueError("missing original organization plan")
        contract = dict(contract, steps=history["steps"])
    if gc.digest(contract) != policy["digest"]:
        raise ValueError("original organization plan changed")
    return compile_graph(contract, parse(policy["groups"]), now=0)


def prepare(db, directory, store, loaded, graph, groups, organized, width, guard):
    """Called under the goal lock. Updated policies commit via the ledger CAS."""
    import goal_runner as runner
    from organization_graph import automatic, compile_graph, gc
    root, goal, tasks = loaded
    previous = _previous(goal) if "organizationPolicy" in goal else None
    if groups is None and graph is None and not previous:
        from organization_upgrade import verify_tick
        verify_tick(directory, goal, tasks, guard, organized)
        return store, loaded, automatic(goal["contract"], width) if organized else None
    if graph and (groups is not None or graph.contract != goal["contract"]):
        raise ValueError("stale organization graph")
    if previous is None and any(t.get("textExecution") or t.get("textAttemptHistory") for t in tasks):
        # Earlier releases kept the custom group only in memory. A digest
        # alone cannot establish the original file constraints and deadline.
        raise ValueError("missing original organization policy")
    location = gc.digest(str(Path(directory).resolve()))
    if previous and goal["organizationPolicy"]["dataDirDigest"] != location:
        raise ValueError("organization lease directory changed")
    # A manual sweep still takes the registered file leases and deadlines.
    overlay = parse(groups) if groups is not None else (graph or previous).groups
    prior = previous._paths() if previous else {}
    locked = [t["goalStep"]["key"] for t in tasks if previous and gc.frozen_step(store, t)]
    graph = compile_graph(goal["contract"], overlay, now=0, previous=previous, locked=locked)
    # Expired untouched groups cannot be revived by an edit either.
    paths = graph._paths()
    now = time.time()
    if any(prior[k][0].deadline <= now < paths[k][0].deadline for k in prior.keys() & paths.keys()):
        raise ValueError("expired organization group")
    policy = dict(groups=json.loads(json.dumps([asdict(g) for g in graph.groups])),
                  digest=goal["digest"], dataDirDigest=location)
    if goal.get("organizationPolicy") != policy:
        # Window views are read-only. Never write through a partial ledger.
        store = runner.ChannelTasks(db)
        current = store._task_ref(root["id"])
        if current != root or any(store.get_task(t["id"]) != t for t in tasks):
            raise ValueError("organization plan changed")
        lock = getattr(guard, "enrollment_lock", None)
        with runner.mr.lock(lock) if lock else nullcontext():
            if not runner.dispatch_fence.granted(guard, store):
                raise ValueError("organization enrollment changed")
            current["goalContract"]["organizationPolicy"] = policy
            store._touch(current)
            store.save()
        loaded = runner.load_goal(store, root["id"])
    return store, loaded, graph


def require_step(goal, task):
    """Also consulted by the channel lifecycle on direct claims and commits."""
    from channel_tasks_base import BlockedError
    policy = goal["organizationPolicy"]
    key = task["goalStep"]["key"]
    owners = [g for g in policy["groups"] if key in g["steps"]]
    if (policy["digest"] != goal["digest"] or len(owners) != 1
            or not time.time() < owners[0]["deadline"]):
        raise BlockedError("organization authority expired or changed")


def require_handoff(db, root, step, expires, row=None):
    from organization_graph import compile_graph
    goal = root["goalContract"]
    from organization_upgrade import handoff
    handoff(db, root, row)
    graphs = []
    if "organizationPolicy" in goal:
        graphs.append(_previous(goal))
    if row and "organizationGroups" in row:
        graphs.append(compile_graph(goal["contract"], parse(row["organizationGroups"]), now=0))
    for graph in graphs:
        if (graph.contract != goal["contract"] or step not in goal["stepIds"]
                or expires > graph._paths()[step][0].deadline):
            raise PermissionError("handoff exceeds organization authority")
