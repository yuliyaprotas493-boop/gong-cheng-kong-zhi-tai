"""Nonblocking resource admission within the host's existing per-goal lock."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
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
    valid.organization_claim = True
    valid.locked_check = locked
    valid.enrollment_lock = getattr(original, "enrollment_lock", None)
    scope = getattr(original, "receipt_scope", "guarded") if original else "manual"
    valid.receipt_scope = [scope, "organization", deadline]
    return valid


def excluded_steps(loaded, view, auto_review):
    """Let affordable siblings proceed if a prepared repair lost its review budget."""
    excluded = {s["id"] for s in view["steps"] if s["state"] in ("requires_recheck", "reconciliation_required")}
    _, goal, tasks = loaded
    if "delegationBinding" not in goal or not any(s["state"] == "ready" and s["repairCount"] for s in view["steps"]):
        return excluded
    ready = {s["id"] for s in view["steps"] if s["state"] == "ready"}
    from delegated_repair import dispatch_fundable
    blocked = {t["id"] for t in tasks if t["id"] in ready and t.get("textAttemptHistory")
               and not dispatch_fundable(goal, t)}
    # Keep the normal preflight and its wait reason if no other work can run.
    if ready - blocked or any(s["state"] in ("ready_finalize", "ready_recover")
                              or auto_review and (s["state"] == "review_required" or s["repairEligible"])
                              for s in view["steps"]):
        excluded.update(blocked)
    return excluded


def claim(stack, graph, data_dir, loaded, view, limit, *, db, elastic, auto_review=False, repair_limit=0, manual=False, excluded=()):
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
        if task["id"] in excluded:
            states[task["goalStep"]["key"]] = "excluded"
        elif task.get("manualRepairAwaitingDispatch") and not manual:
            states[task["goalStep"]["key"]] = "manual_wait"
    active = {t["goalStep"]["key"] for t in tasks if t["state"] == "running"}
    paths = graph._paths()
    # Recovery and finalization need no new dispatch slot. They still adopt
    # evidence, so they must retain the original, unexpired deadline fence.
    now = time.time()
    deadlines = {entry["id"]: paths[entry["key"]][0].deadline for entry in view["steps"]
                 if entry["state"] in ("ready_recover", "ready_finalize")
                 and now < paths[entry["key"]][0].deadline}
    # A verified, finished invocation no longer uses compute capacity. Keep
    # the file conflicts and dependency blocks until explicit reconciliation.
    settled = {t["goalStep"]["key"] for t in tasks if t["state"] == "running"
               and now >= paths[t["goalStep"]["key"]][0].deadline
               and _finished(db, data_dir, goal, t)}
    directory = Path(data_dir) / "organization-leases"

    def choose(snapshot, blocked):
        def admit(key, group):
            return key not in blocked and _acquire(stack, directory, group)
        keys = graph.ready(snapshot, now=time.time(), active=active, settled=settled, limit=limit, admit=admit)
        for key in keys:
            deadlines[goal["stepIds"][key]] = paths[key][0].deadline
        return keys

    if elastic is not None:
        # Construction is deferred until the live allocator has priced each
        # route. Followups retain priority and have their own review prices.
        for entry in view["steps"]:
            if entry["state"] == "ready" and states[entry["key"]] == "ready":
                states[entry["key"]] = "deferred"
    blocked, occupied = _ineligible(db, data_dir, loaded[0], tasks, states, elastic)
    if not choose(states, blocked) and blocked and not deadlines and "deferred" not in states.values():
        if occupied:
            return None, None
        # Preserve the real preflight's wait reason and retry policy.
        choose(states, set())

    def allocate(eligible):
        # Never turn a review or a dependency into a construction candidate.
        snapshot = {k: ("ready" if v == "deferred" and goal["stepIds"][k] in eligible else
                        "accepted" if v == "accepted" else "waiting") for k, v in states.items()}
        keys = choose(snapshot, set())
        return {goal["stepIds"][key] for key in keys}

    return deadlines, allocate if elastic is not None else None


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


def _ineligible(db, directory, root, tasks, states, elastic):
    """Filter before consuming graph widths. No reservation or authority here."""
    import goal_runner as runner
    account = runner.mr.spend_account
    import review_families
    contract = root["goalContract"]["contract"]
    scope = account.scope(db, contract)
    requests = {}
    for task in tasks:
        key = task["goalStep"]["key"]
        if states[key] != "ready" or task["state"] == "paused":
            continue
        run = task.get("textExecution") or {}
        if (run.get("autoReview") or {}).get("status") == "claimed":
            continue  # Recovery must not need a second hold.
        reviewing = run.get("status") == "review_required"
        requests[key] = account.stages.task_allocation(scope, task, review=reviewing)
    if not requests:
        return set(), False
    prices, error = account.routing_snapshot(directory, scope, requests)
    if error:
        return set(), False
    _, registry, index, _ = runner.tt.cfg.snapshot(directory, runner.mr)
    subscription = runner.gc.allows_subscription(contract)
    families = review_families.current(db, root) if any(r.stage == "review" for r in requests.values()) else None
    cache, blocked, occupied = {}, set(), False
    for task in tasks:
        key = task["goalStep"]["key"]
        if key not in requests:
            continue
        review = requests[key].stage == "review"
        run = task.get("textExecution") or {}
        marker = run.get("autoReview") or {}
        owner = marker.get("reviewer", "menxia.1") if review else task["owner"]
        try:
            author = None
            if review and registry["seats"][owner]["bindings"]:
                name = run["invocation"]
                if not runner.mr.identifier(name):
                    raise ValueError("invalid invocation")
                receipt = Path(directory) / "resource-receipts" / (name + ".json")
                author = review_families.route_key(families, runner.goal_review.actual_attempt(json.loads(receipt.read_text())))
            route_key = owner, review, author, task["goalStep"]["effort"]
            if not review and "delegationBinding" in root["goalContract"]:
                route_key += (key,)
            if route_key not in cache:
                bindings = (runner.goal_review.routes(registry, index, owner, author,
                            allow_subscription=subscription) if review and author is not None else
                            registry["seats"][owner]["bindings"] if review else
                            review_families.authors(root["goalContract"], registry, index, owner, subscription, task))
                effort = "max" if review else task["goalStep"]["effort"]
                candidates = runner.mr.goal_bindings(bindings, index, subscription)
                cache[route_key] = _ready_routes(runner, directory, index, candidates, effort, contract, review)
            routes = cache[route_key]
            if not routes:
                blocked.add(key)
                continue
            if prices:
                available = prices.per_step.get(key, prices.available)
                routes = [b for b in routes if (cost := prices.quote(b, index[b["sourceId"]])) is not None
                          and cost <= available]
                if not routes:
                    blocked.add(key)
                    continue
            if elastic is None and not any(runner.tt.pool_capacity.available(
                    Path(directory) / "resource-pools" / (index[b["sourceId"]]["quotaPool"] + ".json"), 1)
                    for b in routes):
                occupied = True
                blocked.add(key)
        except (OSError, KeyError, ValueError, TypeError, runner.ChannelTaskError):
            blocked.add(key)
    return blocked, occupied


def _ready_routes(runner, directory, index, bindings, effort, contract, review):
    """Hints only. Dispatch still validates the original route and live claim."""
    required = {"text", "image"} if contract.get("images") and not review else {"text"}
    selected = []
    quota = None
    for binding in bindings:
        if runner.tt.cfg.binding_problem(binding, index):
            continue
        source = index[binding["sourceId"]]
        model = source["models"][binding["model"]]
        order = model["effortOrder"]
        if not required.issubset(model["capabilities"]):
            continue
        if effort not in ("min", "max") and effort not in order[
                order.index(binding["minEffort"]):order.index(binding["maxEffort"])+1]:
            continue
        if not runner.elastic_schedule.pool_open(directory, source["quotaPool"]):
            continue
        if provider := source.get("quotaProvider"):
            if quota is None:
                quota = runner.mr.qe.read_json(Path(directory) / "quota-live.json")
            if runner.mr.qe.route_evidence(quota, provider, binding["model"])["status"] != "quota_ok":
                continue
        selected.append(binding)
    return selected


def waiting(view):
    return {**view, "actions": [dict(action="organization_check", state="resource_waiting",
                                     reason="pool_reserved", claimIssued=False)]}


def recovery_state(store, task):
    if not task.get("root"):
        return "ready_recover"
    goal = store._task_ref(task["root"])["goalContract"]
    if "organizationPolicy" in goal:
        from organization_policy import require_step
        from channel_tasks import BlockedError
        try:
            require_step(goal, task)
        except BlockedError:
            return "reconciliation_required"
    return "ready_recover"


def _finished(db, directory, goal, task):
    """Only establish that an external call ended. Never adopt or update its output."""
    from functools import partial
    from types import SimpleNamespace
    import goal_runner as runner
    tt, mr = runner.tt, runner.mr
    key = task["id"]
    try:
        with mr.lock(tt.task_lock(db, key), nonblocking=True):
            store = runner.ChannelTasks.goal_view(db, task["root"])
            if store.get_task(key) != task or store._task_ref(task["root"])["goalContract"] != goal:
                return False
            run, step = task["textExecution"], task["goalStep"]
            contract = goal["contract"]
            resources = SimpleNamespace(identifier=mr.identifier, lock=partial(mr.lock, nonblocking=True))
            receipt = tt.recover_claim(directory, task, store.text_input(key), seat=task["owner"],
                        action=step["action"], effort=step["effort"],
                        allow_subscription=runner.gc.allows_subscription(contract),
                        scope=tt.scope_of(directory), resources=resources, images=tt.authorized_images(directory, contract))
            runner.goal_review.actual_attempt(receipt)
            attempts = receipt["attempts"]
            return (bool(run.get("dispatchGeneration")) and receipt.get("dispatchGeneration") == run["dispatchGeneration"]
                    and receipt.get("action") == step["action"] and mr.string(receipt.get("output"))
                    and attempts[-1].get("state") == "response_received"
                    and all(a.get("state") == "preflight_failed" for a in attempts[:-1]))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, runner.ChannelTaskError):
        return False


def inactive(view, goal, graph, groups):
    """An expired claim may now block the whole goal before overlay preparation."""
    actions = []
    if (view["phase"] == "blocked" and "organizationPolicy" in goal
            and (graph is not None or groups is not None)):
        from organization_policy import _previous, parse
        try:
            supplied = tuple(parse(groups)) if groups is not None else graph.groups
            if supplied != _previous(goal).groups:
                raise ValueError("inactive organization changed")
        except ValueError:
            actions.append(dict(action="organization_check", state="requires_recheck"))
    return {**view, "actions": actions}
