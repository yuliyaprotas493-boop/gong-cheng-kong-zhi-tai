"""Reuse a verified ledger across independent reviews and local finalization."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import time

from channel_tasks import ChannelTaskError
from channels import goal_contract as gc
import dispatch_wave
import elastic_schedule as scheduler
import goal_review as review
import model_resources as mr
from receipt_recovery import evidence_groups
import task_text as tt


_PRIORITY = {"ready_recover": 0, "ready_finalize": 1, "review_required": 2, "paused": 3}
_RECHECK = (ChannelTaskError, ValueError, OSError, KeyError, TypeError)
_REVIEWER = "menxia.1"


def _recheck(task, action):
    return {"taskId": task["id"], "action": action, "state": "requires_recheck"}


def _finalize(wave, tasks):
    """All child locks precede the ledger lock. No provider I/O in this path."""
    def operation(task):
        def finalize(store, valid):
            return tt.finalize_reviewed(store, wave.root, task["id"], task["revision"], wave.resources[3])
        return task["id"], finalize

    try:
        with ExitStack() as locks:
            for key in sorted(t["id"] for t in tasks):
                locks.enter_context(mr.lock(tt.task_lock(wave.db, key)))
            results = wave.finalize([operation(t) for t in tasks])
    except _RECHECK:
        return [_recheck(t, "ready_finalize") for t in tasks]
    return [({"taskId": t["id"], "action": "ready_finalize", "state": row["state"],
              "receiptStatus": row["textExecution"]["status"]} if row else _recheck(t, "ready_finalize"))
            for t, row in zip(tasks, results)]


def _recover(wave, tasks, contract):
    """Check receipts outside the ledger and organization locks. Never dispatch."""
    def inspect(store):
        if store._task_ref(wave.window_goal)["goalContract"]["digest"] != contract_digest:
            raise tt.BlockedError("goal changed")
        images = tt.authorized_images(wave.root, contract)
        subscription = gc.allows_subscription(contract)
        evidence = []
        for task in tasks:
            try:
                step = task["goalStep"]
                if (not mr.org.permits(task["owner"], step["action"]) or
                        gc.digest(store._task_ref(task["id"])) != gc.digest(task)):
                    continue
                receipt = tt.claim_evidence(store, wave.root, task, task["revision"], task["owner"],
                                            step["action"], step["effort"], subscription, images)
            except _RECHECK:
                receipt = None  # Omit this claim so its action becomes requires_recheck.
            if receipt is not None:
                evidence.append((task, receipt))
        return evidence

    try:
        contract_digest = gc.digest(contract)
        with ExitStack() as locks:
            for key in sorted(t["id"] for t in tasks):
                locks.enter_context(mr.lock(tt.task_lock(wave.db, key)))
            evidence = wave.call("inspect", tasks[0]["id"], inspect)
            results = wave.recover(evidence, contract_digest)
    except _RECHECK:
        results = {}
    actions = []
    for task in tasks:
        row = results.get(task["id"])
        if row is None:
            actions.append(_recheck(task, "ready_recover"))
        else:
            actions.append({"taskId": task["id"], "action": "ready_recover", "state": row["state"],
                            "receiptStatus": row.get("textExecution", {}).get("status")})
    return actions


def _review(wave, task, factory, allocation=None):
    return review.review_step(wave.db, wave.root, task["id"], expected_revision=task["revision"],
                              factory=factory, authorization_guard=wave.guard, wave=wave, allocation=allocation)


def _serial(wave, tasks, limit, policy, factory):
    actions = []
    for task in tasks:
        marker = task["textExecution"].get("autoReview") or {}
        try:
            result = scheduler.guarded_call(policy, wave.root, marker.get("reviewer", _REVIEWER),
                                            _review, wave, task, factory)
            if result["attempted"] or result["state"] != "review_unconfigured":
                actions.append({"taskId": task["id"], "action": "auto_review", **result})
        except _RECHECK:
            actions.append(_recheck(task, "auto_review"))
        if len(actions) >= limit:
            break
    return actions


def _waiting(task, reason):
    return {"taskId": task["id"], "action": "auto_review", "state": "resource_waiting",
            "reason": reason, "claimIssued": False, "attempted": False}


def _worker(wave, item, policy, factory):
    task, revision, binding, pool = item
    root = wave.root
    registry, _, current, _ = wave.resources
    if current != revision:
        return _waiting(task, "configuration_changed")
    worker = "worker-" + hashlib.sha256(json.dumps(
        [str(wave.db), task["id"], task["revision"], _REVIEWER, "review"]).encode()).hexdigest()
    try:
        with scheduler.reserve(root, mr, _REVIEWER, pool, policy, group=wave.admissions if wave else None) as reason:
            if reason:
                return _waiting(task, reason)
            with mr.agent_capacity(root, worker, registry["agentPool"]["maxConcurrent"], group=wave.admissions) as acquired:
                if not acquired:
                    return _waiting(task, "agent_capacity")
                path = root / "resource-pools" / (pool.pool + ".json")
                with tt.pool_capacity.preclaim(path, pool, group=wave.admissions) as held:
                    if tt.pool_capacity.cooling_until(path) > time.time():
                        return _waiting(task, "pool_unavailable")
                    result = _review(wave, task, factory, (binding, worker, held))
                    return {"taskId": task["id"], "action": "auto_review", **result}
    except BlockingIOError:
        return _waiting(task, "pool_reserved")
    except _RECHECK:
        return _recheck(task, "auto_review")


def _plan_reviews(wave, store, loaded, tasks, limit, policy, contenders):
    """Only opt in when an independent review binding belongs to both the
    department and an explicitly expanded pool. Recovery stays serialized.
    """
    registry, index, _, _ = wave.resources
    pool = registry["agentPool"]
    widths = policy.get("poolSlots", {})
    if (min(limit, len(tasks)) < 2 or pool["maxConcurrent"] < 2 or policy["perSeat"] < 2 or not widths
            or any(t["textExecution"].get("autoReview") is not None for t in tasks)):
        return None
    permitted = [b for b in registry["seats"][_REVIEWER]["bindings"] if b in pool["bindings"]
                 and b["sourceId"] in index and widths.get(index[b["sourceId"]]["quotaPool"], 1) > 1]
    if not permitted:
        return None
    subscription = gc.allows_subscription(loaded[1]["contract"])
    import review_families
    families = review_families.current(wave.db, loaded[0])
    authors = {}
    for task in tasks:
        # Read the original receipt. Never trust a model label from a UI or
        # count a different source name as an independent model.
        run = task["textExecution"]
        try:
            tt.read_output(wave.root, task, store)
            receipt = wave.root / "resource-receipts" / (run["invocation"] + ".json")
            author = review_families.route_key(families, review.actual_attempt(json.loads(receipt.read_text())))
        except _RECHECK:
            # The individual checks can isolate one stale author receipt.
            return None
        bindings = review.routes(registry, index, _REVIEWER, author, allow_subscription=subscription)
        if (not any(b in permitted for b in bindings)
                or not mr.org.permits(_REVIEWER, "review", author_seat=run["seat"])):
            return None
        authors[task["id"]] = author
    return scheduler.select(wave.root, loaded, set(authors), limit, policy, subscription, mr, tt.cfg,
                            contenders, review_authors=authors, spend_scope=mr.spend_account.scope(wave.db, loaded[1]["contract"]))


def schedule(db, root, store, loaded, steps, limit, auto_review, policy, factory, guard, contenders):
    """Respect recovery, delivery, review and repair priority across mixed waves."""
    entries = sorted((s for s in steps if s["state"] in _PRIORITY), key=lambda s: _PRIORITY[s["state"]])
    actions = []
    while entries and len(actions) < limit:
        state = entries[0]["state"]
        group = [s for s in entries if s["state"] == state]
        remaining = limit - len(actions)
        if (len(group) < 2 or remaining < 2) and not dispatch_wave.active_window(store):
            break
        result = _batch(db, root, store, loaded, group, remaining, auto_review, policy, factory, guard, contenders)
        if result is None:
            break
        entries = entries[len(group):]
        actions.extend(result)
        if entries and result and len(actions) < limit:
            # A completed child can wake its parent or a new approval may
            # have arrived while checking receipts. Reload before planning.
            import goal_runner
            store = tt.fence.tick_store(goal_runner.ChannelTasks, db, loaded[0]["id"], policy, guard)
            loaded = goal_runner.load_goal(store, loaded[0]["id"])
            if loaded[0]["state"] not in ("queued", "waiting"):
                return [], actions
            active = goal_runner.snapshot_states(store, loaded[2])
            entries = [s for s in entries if active.get(s["id"]) == s["state"]]
    return entries, actions


def _batch(db, root, store, loaded, entries, limit, auto_review, policy, factory, guard, contenders):
    state = entries[0]["state"]
    recovery = state == "ready_recover" and dispatch_wave.active_window(store)
    if not recovery and state != "ready_finalize" and (state != "review_required" or not auto_review):
        return None
    children = {t["id"]: t for t in loaded[2]}
    tasks = [children[e["id"]] for e in entries]
    if any(t.get("manualRepairAwaitingDispatch", False) is not False for t in tasks):
        return None
    if recovery:
        tasks = tasks[:limit]
        wave = dispatch_wave.for_batch(db, root, store, guard, [t["id"] for t in tasks], recovery=True)
        if wave is None:
            return None
        return [action for group in evidence_groups(wave.root, tasks, mr)
                for action in _recover(wave, group, loaded[1]["contract"])]
    if state == "ready_finalize":
        tasks = tasks[:limit]
        if any((t["textExecution"].get("review") or {}).get("method") != "model" for t in tasks):
            return None
    else:
        if time.time() >= loaded[1]["contract"]["expiresAt"]:
            return None
        tasks = [t for t in tasks if review.due(t)]
    wave = dispatch_wave.for_batch(db, root, store, guard, [t["id"] for t in tasks])
    if wave is None:
        return None
    if state == "ready_finalize":
        return _finalize(wave, tasks)
    if all((t["textExecution"].get("autoReview") or {}).get("status") == "claimed"
           for t in tasks[:limit]):
        # No adapter or capacity should be needed to settle completed reviews.
        from review_recovery import recover
        return [action for group in evidence_groups(wave.root, tasks[:limit], mr, review=True)
                for action in recover(wave, group)]
    try:
        plan = _plan_reviews(wave, store, loaded, tasks, limit, policy, contenders)
    except _RECHECK:
        # A malformed allocation must not turn into implicit serial grants.
        return [_recheck(t, "auto_review") for t in tasks[:limit]]
    if plan is None:
        return _serial(wave, tasks, limit, policy, factory)
    selected, reason = plan
    if reason:
        return [_waiting(task, reason) for task in tasks[:limit]]
    with ThreadPoolExecutor(max_workers=len(selected)) as workers:
        return list(workers.map(lambda item: _worker(wave, item, policy, factory), selected))
