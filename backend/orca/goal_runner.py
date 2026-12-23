#!/usr/bin/env python3
"""Run a bounded, explicitly authorized text DAG in the existing channel ledger.

This is a local host entry point, not a second task service. No automatic goal
creation from chat, no tool writes, no paid model or implicit user acceptance.
"""
from contextlib import ExitStack
import hashlib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import model_resources as mr
import task_text as tt
import goal_review
from result_scope import dispatch_state
import elastic_schedule
import goal_response
import dispatch_fence
import organization_leases as leases_api
from channel_tasks import ChannelTasks, ChannelTaskError, BlockedError
from channels import goal_contract as gc


def load_goal(store, goal_id):
    root = store.get_task(goal_id)
    goal = root.get("goalContract")
    if not isinstance(goal, dict) or goal.get("version") != 1 or goal.get("digest") != gc.digest(goal.get("contract")):
        raise BlockedError("goal contract not verified")
    gc.validate(goal["contract"], mr.org.permits)
    children = gc.active_plan_children(store, root)
    if (type(goal.get("dispatchCount")) is not int or goal["dispatchCount"] < 0
            or type(goal.get("planRevision", 1)) is not int or goal.get("planRevision", 1) < 1):
        raise BlockedError("invalid goal plan counters")
    return root, goal, children


def step_state(store, task):
    return _step_state(store, task, None)


def snapshot_states(store, children):
    active = [t for t in children if t["state"] not in ("completed", "failed", "paused", "cancelled")]
    ancestry = store.snapshot_ancestry(active) if hasattr(store, "snapshot_ancestry") else None
    return {t["id"]: _step_state(store, t, ancestry) for t in children}


def _step_state(store, task, ancestry):
    run = task.get("textExecution") or {}
    if task["state"] == "completed":
        try:
            valid = gc.accepted(task) and run["inputDigest"] == hashlib.sha256(
                store.text_input(task["id"]).encode()).hexdigest()
        except (KeyError, TypeError, ValueError):
            return "reconciliation_required"
        return "accepted" if valid else "reconciliation_required"
    if task["state"] in ("failed", "paused", "cancelled"):
        return task["state"]
    try:
        if ancestry is None:
            store._require_unblocked_ancestry(task)
        elif ancestry.get(task["id"]) is not True:
            return "approval_or_ancestor"
    except ChannelTaskError:
        return "approval_or_ancestor"
    if run.get("status") == "review_recorded":
        return "ready_finalize"
    if run.get("status") in ("review_required", "review_rejected", "reconciliation_required"):
        return run["status"]
    if run.get("status") == "claimed":
        if run.get("claimRevision") != task["revision"] or task["state"] != "running":
            return "reconciliation_required"
        try:
            if run.get("inputDigest") != hashlib.sha256(store.text_input(task["id"]).encode()).hexdigest():
                return "reconciliation_required"
        except (ChannelTaskError, KeyError, TypeError, ValueError):
            return "reconciliation_required"
        return leases_api.recovery_state(store, task)
    if (run and run.get("status") not in ("claimed", "resource_waiting")) or (not run and task["state"] == "running"):
        return "reconciliation_required"
    return gc.launch_blocker(store, task) or "ready"


def status(db, goal_id, *, data_dir=None):
    store = ChannelTasks.goal_view(db, goal_id)
    return snapshot_status(store, goal_id, load_goal(store, goal_id), db=db, data_dir=data_dir)


def snapshot_status(store, goal_id, loaded, *, db=None, data_dir=None, check_proof=True):
    root, goal, children = loaded
    states = snapshot_states(store, children)
    data_dir = data_dir or (Path(db).resolve().parent if db else None)
    steps = [{"id": t["id"], "key": t.get("goalStep", {}).get("key"), "seat": t["owner"],
              "state": dispatch_state(store, t, goal, states[t["id"]], data_dir), "revision": t["revision"],
              "autoReviewState": ((t.get("textExecution") or {}).get("autoReview") or {}).get("status"),
              "repairCount": len(t.get("textAttemptHistory", [])),
              "repairEligible": t["state"] == "paused" and gc.repair_blocker(store, t, 3) is None} for t in children]
    from delegated_goal import delivery_status
    report = goal_response.status(root, goal, goal_id, steps, gc.plan_snapshot(store, root), time.time())
    return delivery_status(db or getattr(store, 'path', None), root, report, store=store, children=children, data_dir=data_dir) if check_proof else report


def next_action(store, task, goal, auto_review, repair_limit, manual_repair_dispatch=False):
    manual_pending = task.get("manualRepairAwaitingDispatch", False)
    if type(manual_pending) is not bool or (manual_pending and not manual_repair_dispatch):
        return None
    state = step_state(store, task)
    if auto_review and state == "review_required" and goal_review.due(task) and time.time() < goal["contract"]["expiresAt"]:
        return "auto_review"
    if auto_review and repair_limit and state == "paused" and gc.repair_blocker(store, task, repair_limit) is None:
        return "prepare_repair"
    return state if state in ("ready", "ready_finalize", "ready_recover") else None


def parallel_construction(store, loaded, *, limit, parallelism, auto_review, repair_limit, pooled=False,
                          manual_repair_dispatch=False, allowed=None, excluded=()):
    """Select only independent ready work, shared workers may serve one seat concurrently."""
    root, goal, children = loaded
    capacity = min(limit, parallelism, goal["contract"]["maxDispatches"] - goal["dispatchCount"])
    if capacity < 2 or root["state"] not in ("queued", "waiting"):
        return []
    chosen, seats = [], set()
    for task in children:
        if task["id"] in excluded or (allowed is not None and task["id"] not in allowed):
            continue
        action = next_action(store, task, goal, auto_review, repair_limit, manual_repair_dispatch)
        if action is not None and action != "ready":
            return []
        if action == "ready" and (pooled or task["owner"] not in seats) and len(chosen) < capacity:
            chosen.append(task)
            seats.add(task["owner"])
    return chosen if len(chosen) > 1 else []


def department_worker(revision, db, data_dir, task, factory, guard, subscription, manual_repair_dispatch=False, binding=None, admission=None, wave=None):
    if revision is None:
        return run_construction(db, data_dir, task, factory, guard, subscription,
                                manual_repair_dispatch=manual_repair_dispatch)
    registry, _, current = wave.resources[:3] if wave else tt.cfg.snapshot(data_dir, mr)[1:]
    waiting = {"taskId": task["id"], "state": "resource_waiting", "action": "ready", "claimIssued": False}
    if revision != current:
        return {**waiting, "reason": "configuration_changed"}
    pool = registry["agentPool"]
    worker = "worker-" + hashlib.sha256(json.dumps([str(Path(db).resolve()), task["id"],
                                                     task["revision"]]).encode()).hexdigest()
    with mr.agent_capacity(data_dir, worker, pool["maxConcurrent"], group=wave.admissions if wave else None) as acquired:
        if not acquired:
            return {**waiting, "reason": "agent_capacity"}
        return run_construction(db, data_dir, task, factory, guard, subscription,
                                worker=(worker, revision, binding, admission), manual_repair_dispatch=manual_repair_dispatch, wave=wave)


def run_construction(db, data_dir, task, factory, authorization_guard=None, allow_subscription=False, worker=None,
                     manual_repair_dispatch=False, wave=None):
    try:
        step = task["goalStep"]
        row = tt.run_task(db, data_dir, task["id"], seat=task["owner"], action=step["action"],
                          effort=step["effort"], allow_subscription=allow_subscription, expected_revision=task["revision"], factory=factory,
                          manual_repair_dispatch=manual_repair_dispatch,
                          **({"worker": worker} if worker else {}), **({"wave": wave} if wave else {}),
                          **({"authorization_guard": authorization_guard} if authorization_guard is not None else {}))
        if row.get("dispatchPreflight"):
            return {"taskId":task["id"], "action":"ready", "state":"resource_waiting",
                    "reason":row["dispatchPreflight"], "claimIssued":False}
        return {"taskId": task["id"], "action": "ready", "state": row["state"],
                "receiptStatus": row.get("textExecution", {}).get("status")}
    except (ChannelTaskError, ValueError, OSError):
        return {"taskId": task["id"], "action": "ready", "state": "requires_recheck"}


def elastic_batch(db, data_dir, loaded, view, limit, policy, factory, guard, manual, contenders=1, store=None, allowed=None, allocate=None):
    """One wave only. Even singleton work must obey the pool fence."""
    root, goal, children = loaded
    ready = {s["id"] for s in view["steps"] if s["state"] == "ready"}
    ready = {t["id"] for t in children if t["id"] in ready and
             (t.get("manualRepairAwaitingDispatch", False) is False or
              (manual and t.get("manualRepairAwaitingDispatch") is True))}
    if allowed is not None and allocate is None:
        ready.intersection_update(allowed)
    if not ready or root["state"] not in ("queued", "waiting"):
        return {**view, "actions": []}
    subscription = gc.allows_subscription(goal["contract"])
    batch, reason = elastic_schedule.select(data_dir, loaded, ready, limit, policy, subscription, mr, tt.cfg, contenders, mr.spend_account.scope(db, goal["contract"]), **({"allocate": allocate} if allocate else {}))
    if reason:
        return {**view, "actions": [{"action": "elastic_plan", "state": "resource_waiting",
                                    "reason": reason, "claimIssued": False}]}

    import dispatch_wave
    common = leases_api.shared_guard(guard, allowed)
    wave = dispatch_wave.for_batch(db, data_dir, store, common, [item[0]["id"] for item in batch]) if not allowed or common else None
    def execute(item):
        task, revision, binding, pool = item
        with elastic_schedule.reserve(data_dir, mr, task["owner"], pool, policy, group=wave.admissions if wave else None) as reason:
            if reason:
                return {"taskId": task["id"], "action": "ready", "state": "resource_waiting",
                        "reason": reason, "claimIssued": False}
            worker_guard = wave.guard if wave else leases_api.task_guard(guard, allowed, task)
            return department_worker(revision, db, data_dir, task, factory, worker_guard, subscription, manual, binding, pool, wave)

    if len(batch) == 1:
        actions = [execute(batch[0])]
    else:
        with ThreadPoolExecutor(max_workers=len(batch)) as executor:
            actions = dispatch_wave.construct(executor, execute, batch, wave, goal["dispatchCount"] == 0, policy["workerMiB"])
    return {**status(db, root["id"], data_dir=data_dir), "actions": actions}


def tick(db, data_dir, goal_id, *, limit=4, factory=mr.open_client, auto_review=False, repair_limit=0,
         parallelism=1, authorization_guard=None, manual_repair_dispatch=False, formal_only=False, elastic=None, contenders=1, graph=None, organized=False, groups=None):
    """One bounded sweep; independent construction can run concurrently when enabled."""
    if elastic is not None:
        elastic_schedule.validate(elastic)
        if formal_only or type(parallelism) is not int or parallelism != 1:
            raise ValueError("elastic mode excludes fixed lanes and formal-only execution")
    if type(parallelism) is not int or not 1 <= parallelism <= 4:
        raise ValueError("parallelism must be 1–4")
    if type(auto_review) is not bool:
        raise ValueError("explicit review authorization required")
    if type(repair_limit) is not int or not 0 <= repair_limit <= 3:
        raise ValueError("repair limit must be 0–3")
    if type(manual_repair_dispatch) is not bool:
        raise ValueError("explicit manual repair dispatch decision required")
    maximum = max(20, elastic.get("maxWorkers", 20)) if elastic is not None else 20
    if type(limit) is not int or not 1 <= limit <= maximum:
        raise ValueError(f"tick limit must be 1–{maximum}")
    actions = []
    with mr.lock(tt.task_lock(db, goal_id)), ExitStack() as leases:
        store = dispatch_fence.tick_store(ChannelTasks, db, goal_id, elastic, authorization_guard)
        loaded = load_goal(store, goal_id)
        view = snapshot_status(store, goal_id, loaded, db=db, data_dir=data_dir)
        from delegated_goal import tick_allowed
        if not tick_allowed(db, loaded[1], authorization_guard, channel=loaded[0].get("channel_id", "")) or not dispatch_fence.granted(authorization_guard, store):
            return {**view, "actions": [{"action": "authorization_check", "state": "requires_recheck"}]}
        excluded = {s["id"] for s in view["steps"] if s["state"] in ("requires_recheck", "reconciliation_required")}
        if view["phase"] not in ("ready", "waiting") and not repair_available(view, repair_limit):
            report = leases_api.inactive(view, loaded[1], graph, groups)
            if any(s["state"] == "requires_recheck" for s in view["steps"]) and view["phase"] == "blocked" and not report["actions"]:
                report["actions"].append(dict(action="context_check", state="requires_recheck"))
            return report
        allowed = allocate = None
        from organization_policy import prepare
        try:
            store, loaded, graph = prepare(db, data_dir, store, loaded, graph, groups, organized, limit, authorization_guard)
        except ValueError:
            return {**view, "actions": [{"action": "organization_check", "state": "requires_recheck"}]}
        if graph is not None:
            allowed, allocate = leases_api.claim(leases, graph, data_dir, loaded, view, limit, db=db, elastic=elastic, manual=manual_repair_dispatch,
                                       auto_review=auto_review, repair_limit=repair_limit)
            if allowed is None:
                return leases_api.waiting(view)
        pool_revision = None
        if not formal_only and parallelism > 1 and os.getenv("CONSOLE_DEPARTMENT_WORKERS") == "1":
            _, registry, _, pool_revision = tt.cfg.snapshot(data_dir, mr)
            if not registry["agentPool"]["maxConcurrent"]:
                pool_revision = None
        batch = parallel_construction(store, loaded, limit=limit, parallelism=parallelism,
                                      auto_review=auto_review, repair_limit=repair_limit, pooled=bool(pool_revision),
                                      manual_repair_dispatch=manual_repair_dispatch, allowed=allowed, excluded=excluded)
        if batch:
            allow_subscription = gc.allows_subscription(loaded[1]["contract"])
            with ThreadPoolExecutor(max_workers=len(batch)) as executor:
                futures = [executor.submit(department_worker, pool_revision, db, data_dir, task, factory, leases_api.task_guard(authorization_guard, allowed, task),
                                           allow_subscription, manual_repair_dispatch) for task in batch]
                actions = [future.result() for future in futures]
            return {**status(db, goal_id, data_dir=data_dir), "actions": actions}
        entries = [s for s in view["steps"] if s["id"] not in excluded and (allowed is None or s["id"] in allowed)]
        common = leases_api.shared_guard(authorization_guard, allowed)
        if elastic is not None and (not allowed or common is not None):
            import elastic_followups
            entries, actions = elastic_followups.schedule(db, data_dir, store, loaded, entries, limit,
                auto_review, elastic, factory, common, contenders)
            if actions:
                store = None
        for entry in entries:
            if len(actions) >= limit:
                break
            if store is None:
                store = ChannelTasks(db)
                loaded = load_goal(store, goal_id)
            root, goal, children = loaded
            if root["state"] not in ("queued", "waiting"):
                break
            if entry["id"] not in goal["stepIds"].values():
                continue
            task = store.get_task(entry["id"])
            if next_action(store, task, goal, auto_review, repair_limit, manual_repair_dispatch) is None:
                continue
            store = ChannelTasks(db)
            loaded = load_goal(store, goal_id)
            root, goal, children = loaded
            if root["state"] not in ("queued", "waiting"):
                break
            if entry["id"] not in goal["stepIds"].values():
                continue
            task = store.get_task(entry["id"])
            state = next_action(store, task, goal, auto_review, repair_limit, manual_repair_dispatch)
            if state in ("ready", "auto_review", "prepare_repair") and allowed is not None and entry["id"] not in allowed:
                continue
            if state is None or (elastic is not None and state == "ready"):
                continue
            store = None
            guard = leases_api.task_guard(authorization_guard, allowed, task)
            try:
                if guard is not None and guard() is not True:
                    raise BlockedError("automatic enrollment changed")
                if state == "prepare_repair":
                    row = goal_review.prepare_repair(db, data_dir, task["id"], expected_revision=task["revision"], limit=repair_limit, authorization_guard=guard)
                    actions.append({"taskId": task["id"], "action": "prepare_repair", "state": row["state"]})
                    continue
                if state == "auto_review":
                    marker = task["textExecution"].get("autoReview") or {}
                    outcome = elastic_schedule.guarded_call(
                        elastic, data_dir, marker.get("reviewer", "menxia.1"), goal_review.review_step,
                        db, data_dir, task["id"], expected_revision=task["revision"], factory=factory,
                        **({"authorization_guard": guard} if guard is not None else {}))
                    # An unconfigured reviewer consumes no action slot or model quota.
                    if outcome["attempted"] or outcome["state"] != "review_unconfigured":
                        actions.append({"taskId": task["id"], "action": "auto_review", **outcome})
                    continue
                if state == "ready_finalize":
                    row = tt.finalize_task(db, data_dir, task["id"], expected_revision=task["revision"], authorization_guard=guard)
                else:
                    step = task["goalStep"]
                    row = tt.run_task(db, data_dir, task["id"], seat=task["owner"], action=step["action"],
                        effort=step["effort"], allow_subscription=gc.allows_subscription(goal["contract"]), expected_revision=task["revision"], factory=factory,
                        manual_repair_dispatch=manual_repair_dispatch,
                        **({"authorization_guard": guard} if guard is not None else {}))
                if row.get("dispatchPreflight"):
                    actions.append({"taskId":task["id"], "action":state, "state":"resource_waiting",
                                    "reason":row["dispatchPreflight"], "claimIssued":False})
                else:
                    actions.append({"taskId": task["id"], "action": state, "state": row["state"],
                                    "receiptStatus": row.get("textExecution", {}).get("status")})
            except (ChannelTaskError, ValueError, OSError):
                # Do not expose private paths or credentials in a status report.
                actions.append({"taskId": task["id"], "action": state, "state": "requires_recheck"})
        if elastic is not None and not actions:
            return elastic_batch(db, data_dir, loaded, view, limit, elastic, factory,
                                 authorization_guard, manual_repair_dispatch, contenders, store, allowed, allocate)
        return {**status(db, goal_id, data_dir=data_dir), "actions": actions}


def repair_available(report, limit):
    return bool(limit and report["phase"] == "blocked" and any(s.get("repairEligible") and s["repairCount"] < limit for s in report["steps"]))


def watch(db, root, goal_id, *, interval=30, limit=4, auto_review=False, repair_limit=0, parallelism=1,
          manual_repair_dispatch=False, elastic=None):
    if not 5 <= interval <= 300:
        raise ValueError("watch interval must be 5–300 seconds")
    while True:
        report = tick(db, root, goal_id, limit=limit, auto_review=auto_review, repair_limit=repair_limit,
                      parallelism=parallelism, manual_repair_dispatch=manual_repair_dispatch, elastic=elastic)
        print(json.dumps(report, ensure_ascii=False), flush=True)
        if (report["phase"] not in ("ready", "waiting")
                and not (auto_review and repair_available(report, repair_limit))) or any(a["state"] == "requires_recheck" for a in report["actions"]):
            return report
        # Do not impose the idle polling delay between proven local transitions.
        # Resource waits, stale receipts and empty sweeps still sleep normally.
        if any(a.get("state") in ("completed", "review_recorded", "review_rejected")
               or (a.get("action") == "prepare_repair" and a.get("state") == "queued")
               or a.get("receiptStatus") == "review_required" for a in report["actions"]):
            continue
        # A host can stop this process; this is not a promise of remote cancel.
        time.sleep(interval)


def main(argv=None):
    from goal_runner_cli import parse
    args = parse(argv, __doc__)
    try:
        if args.command == "create":
            row = ChannelTasks(args.db).create_goal(args.channel, json.loads(Path(args.input).read_text()))
            result = status(args.db, row["id"])
        elif args.command == "status":
            result = status(args.db, args.goal_id, data_dir=args.data_dir)
        elif args.command == "tick":
            result = tick(args.db, args.data_dir, args.goal_id, limit=args.limit, auto_review=args.auto_review,
                          repair_limit=args.repair_limit, parallelism=args.parallelism, elastic=args.elastic,
                          manual_repair_dispatch=args.manual_repair_dispatch)
        elif args.command == "watch":
            watch(args.db, args.data_dir, args.goal_id, interval=args.interval, limit=args.limit,
                  auto_review=args.auto_review, repair_limit=args.repair_limit, parallelism=args.parallelism, elastic=args.elastic,
                  manual_repair_dispatch=args.manual_repair_dispatch)
            return 0
        else:
            ChannelTasks(args.db).accept_goal(args.goal_id, expected_revision=args.expected_revision, evidence=args.user_evidence, data_dir=args.data_dir)
            result = status(args.db, args.goal_id, data_dir=args.data_dir)
    except (ChannelTaskError, ValueError, OSError) as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
