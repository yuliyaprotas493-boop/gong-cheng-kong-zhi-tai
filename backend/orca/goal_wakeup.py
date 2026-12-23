"""Opt-in watchdog wakeups."""
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path

from task_snapshot import JsonSnapshot
import elastic_schedule
import goal_queue as queue
from goal_queue import enrollment_matches, inspection_stamp, load_state, take_slot, worker_lock


def read_config(path):
    raw = json.loads(Path(path).read_text())
    if not isinstance(raw, dict) or not {"version", "db", "dataDir", "goals"} <= set(raw) <= {"version", "db", "dataDir", "goals", "maxConcurrent", "stepParallelism", "elastic", "organization"} or type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("invalid wakeup configuration")
    elastic_schedule.validate_wakeup_limits(raw)
    for key in ("db", "dataDir"):
        if not isinstance(raw[key], str) or not Path(raw[key]).is_absolute():
            raise ValueError("explicit absolute host paths required")
    if not isinstance(raw["goals"], list) or len(raw["goals"]) > 100:
        raise ValueError("invalid goal list")
    seen = set()
    for row in raw["goals"]:
        if (not isinstance(row, dict) or not {"id", "authorizationDigest", "autoReview", "repairLimit"} <= set(row) <= {"id", "authorizationDigest", "autoReview", "repairLimit", "replanLimit", "engineering", "attachments", "enrollmentId", "delegation", "approvedPlan", "projectId", "acceptedCostMicros", "organizationGroups"}
                or not isinstance(row["id"], str) or not row["id"] or row["id"] in seen
                or not isinstance(row["authorizationDigest"], str) or len(row["authorizationDigest"]) != 64
                or any(c not in "0123456789abcdef" for c in row["authorizationDigest"])
                or type(row["autoReview"]) is not bool or type(row["repairLimit"]) is not int
                or not 0 <= row["repairLimit"] <= 3
                or type(row.get("replanLimit", 0)) is not int or not 0 <= row.get("replanLimit", 0) <= 3):
            raise ValueError("invalid explicit goal enrollment")
        if "delegation" in row or "approvedPlan" in row:
            from delegated_goal import validate
            validate(row.get("delegation"))
            if not row.get("approvedPlan") or not row["autoReview"] or row.get("replanLimit") or "engineering" in row:
                raise ValueError("invalid delegated enrollment")
        if "enrollmentId" in row:
            value = row["enrollmentId"]
            if not isinstance(value, str) or len(value) != 32 or any(c not in "0123456789abcdef" for c in value):
                raise ValueError("invalid enrollment identity")
        if "engineering" in row:
            from goal_engineering import validate
            validate(row["engineering"])
        if "attachments" in row:
            from seat_files import artifact_root, validate as validate_attachments
            validate_attachments(row["attachments"], artifact_root(raw["dataDir"]))
        seen.add(row["id"])
    queue.projects_for(raw)
    from owner_session import checked
    return checked(raw)


def authorization_digest(db, root):
    contract = root["goalContract"]["contract"]
    data = [str(Path(db).resolve()), root["id"], root["channel_id"], root["goalContract"]["version"],
            {k: v for k, v in contract.items() if k != "steps"}]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def inspect_goal(config, row, *, store=None):
    import goal_runner as gr
    from channel_tasks import ChannelTasks
    import goal_review
    if store is None:
        store = (ChannelTasks(config["db"]) if row.get("replanLimit")
                 else ChannelTasks.goal_view(config["db"], row["id"]))
    root, goal, children = gr.load_goal(store, row["id"])
    from delegated_goal import dispatchable
    if not dispatchable(config, row, root) or authorization_digest(config["db"], root) != row["authorizationDigest"]:
        return "authorization_changed"
    if root["state"] not in ("queued", "waiting"):
        return root["state"]
    if "engineering" in row:
        from goal_engineering import pending_tasks
        if pending_tasks(store, root, goal, children, row["engineering"], gr.step_state):
            return "ready"
    from result_scope import snapshot_dispatch
    dispatch = snapshot_dispatch(store, goal, config.get("dataDir"))
    for task in children:
        manual = task.get("manualRepairAwaitingDispatch", False)
        if type(manual) is not bool:
            return "inspection_error"
        if manual:
            continue
        state = dispatch(task, gr.step_state(store, task))
        if state in ("ready", "ready_finalize", "ready_recover"):
            return "ready"
        if row["autoReview"] and state == "review_required" and time.time() < goal["contract"]["expiresAt"] and goal_review.due(task):
            return "ready"
        if state == "paused" and gr.next_action(store, task, goal, row["autoReview"], row["repairLimit"]) == "prepare_repair":
            return "ready"
    if row.get("replanLimit", 0):
        from goal_replan_policy import due
        if due(store, root, goal, children, row["replanLimit"], gr.gc):
            return "ready"
    return "waiting"


def advance_goal(config, row, *, config_path=None, manual_repair_dispatch=False, contenders=1):
    import goal_runner as gr
    import dispatch_fence
    if "delegation" in row and config_path is None:
        raise ValueError("live enrollment required")
    if "engineering" in row and config_path is not None:
        from goal_engineering import advance
        def engineering_digest(db, root):
            return None if "delegationBinding" in root["goalContract"] else authorization_digest(db, root)
        result = advance(config, row, config_path, read_config, engineering_digest)
        if result is not None:
            return result
    if row.get("replanLimit", 0) and config_path is not None:
        import goal_planner
        from channel_tasks import ChannelTasks
        from goal_replan_policy import due, REASON
        def guard(store, root, goal, children, pending):
            return (enrollment_matches(read_config(config_path), config, row)
                    and authorization_digest(config["db"], root) == row["authorizationDigest"]
                    and due(store, root, goal, children, row["replanLimit"], gr.gc, pending=pending))
        store = ChannelTasks(config["db"])
        loaded = gr.load_goal(store, row["id"])
        if guard(store, *loaded, False):
            result = elastic_schedule.guarded_call(config.get("elastic"), config["dataDir"], "muse.1",
                goal_planner.replan, config["db"], config["dataDir"], row["id"], REASON, automatic_guard=guard)
            if result.get("state") == "resource_waiting" and result.get("claimIssued") is False:
                return {"actions": [{"action": "replan_proposal", **result}]}
            return {"actions": [{"action": "replan_proposal", "state": result["state"] if result["state"] == "proposal_ready" else "requires_recheck"}]}
        if not enrollment_matches(read_config(config_path), config, row):
            return {"actions": [{"action": "replan_proposal", "state": "requires_recheck"}]}

    lanes = config.get("stepParallelism", 1)
    def check(snapshot):
        from channel_tasks import ChannelTasks
        current = read_config(config_path)
        if not enrollment_matches(current, config, row):
            return False
        store = snapshot if snapshot is not None else ChannelTasks.goal_view(config["db"], row["id"])
        root = store.get_task(row["id"])
        from delegated_goal import dispatchable
        from organization_upgrade import enroll
        return (dispatchable(config, row, root) and authorization_digest(config["db"], root) == row["authorizationDigest"]
                and enroll(enrolled, current, row, root))
    def enrolled():
        return check(None)
    if config_path is not None:
        enrolled.enrollment_lock = JsonSnapshot(config_path).lock_path
        dispatch_fence.bind_store_check(enrolled, check)
    scope = queue.authority_row(row)
    scope.pop("organizationGroups", None)  # Locked paths are checked per step.
    enrolled.receipt_scope = [scope, {k: v for k, v in config.items() if k != "goals"}]
    return gr.tick(config["db"], config["dataDir"], row["id"], limit=lanes,
                   organized=config.get("organization", False), groups=row.get("organizationGroups"), auto_review=row["autoReview"], repair_limit=row["repairLimit"],
                   **({"elastic": config["elastic"], "contenders": contenders} if "elastic" in config else {"parallelism": lanes}),
                   manual_repair_dispatch=manual_repair_dispatch,
                   **({"authorization_guard": enrolled} if config_path is not None else {}))


def cycle(path, *, inspect=inspect_goal, advance=advance_goal, clock=time.time, projects=None):
    """Claim one goal under a short lock, then execute independently."""
    path = Path(path).resolve()
    lock_path = str(path) + ".worker.lock"
    store = JsonSnapshot(str(path) + ".state.json")
    with ExitStack() as held:
        try:
            with worker_lock(lock_path, nonblocking=True):
                config = read_config(path)
                data, revision = load_state(store)
                if not take_slot(path, config, held):
                    return {"state": "busy"}
                before = json.dumps(data, sort_keys=True)
                last = data["last"]
                now = clock()
                projects = projects if projects is not None else queue.projects_for(config)
                rows = queue.ranked(config["goals"], last, projects, data.get("projectTurns"))
                chosen = None
                scan_store = None
                for row in rows:
                    tid = row["id"]
                    prior = last.get(tid, {})
                    stamp = inspection_stamp(config, row)
                    if not queue.due(prior, stamp, now, data):
                        continue
                    goal_lock = str(path) + ".goal-" + hashlib.sha256(tid.encode()).hexdigest() + ".lock"
                    probe = ExitStack()
                    try:
                        probe.enter_context(worker_lock(goal_lock, nonblocking=True))
                    except BlockingIOError:
                        probe.close()
                        continue
                    try:
                        scan_store, state = queue.inspect_candidate(config, row, inspect, inspect_goal, scan_store, stamp)
                        if state == "memory_pressure":
                            return queue.defer_inspection(store, revision, data, config, tid, prior, now, stamp)
                        if state != "ready":
                            last[tid] = {"at": now, "retryAt": now + 30, "state": state,
                                         "stamp": stamp, "turn": prior.get("turn", 0)}
                            continue
                        if not enrollment_matches(read_config(path), config, row):
                            return {"state": "configuration_changed"}
                        contenders = queue.contenders(config, last, now)
                        receipt = queue.start(data, tid, prior, now)
                        queue.note_turn(data, projects, tid, receipt[0])
                        data["last"] = {r["id"]: last[r["id"]] for r in rows if r["id"] in last}
                        store.commit(revision, data)
                        chosen = row
                        held.callback(probe.pop_all().close)
                        break
                    finally:
                        probe.close()
                if chosen is None:
                    data["last"] = {r["id"]: last[r["id"]] for r in rows if r["id"] in last}
                    if json.dumps(data, sort_keys=True) != before:
                        store.commit(revision, data)
                    return {"state": "idle"}
        except BlockingIOError:
            return {"state": "busy"}
        scan_store = None  # release all scanned goals before running the selected one
        actions, advancing = [], False
        try:
            if not enrollment_matches(read_config(path), config, chosen) or inspect(config, chosen) != "ready":
                state = "recheck"
            else:
                advancing = True
                result = advance(config, chosen, config_path=path, contenders=contenders) if advance is advance_goal else advance(config, chosen)
                actions = result.get("actions") or []
                if actions and all(a.get("state") == "resource_waiting" and a.get("claimIssued") is False for a in actions):
                    state = "resource_waiting"
                else:
                    state = "action_processed" if actions and not any(a.get("state") in ("requires_recheck", "stale_receipt") for a in actions) else "recheck"
        except MemoryError:
            state = "execution_error" if advancing else "resource_waiting"
            if not advancing:
                actions = [{"reason": "memory_pressure", "claimIssued": False}]
        except Exception:
            state = "execution_error"
        with worker_lock(lock_path):
            data, revision = load_state(store)
            entry = queue.finish(data, state, receipt, stamp, actions, clock())
            queue.note_turn(data, projects, chosen["id"], entry["turn"])
            data["last"][chosen["id"]] = entry
            store.commit(revision, data)
        result = {"state": state, "goalId": chosen["id"]}
        if state == "resource_waiting":
            result.update(reason=entry["reason"], retryAt=entry["retryAt"])
        return result


def serve(path, *, parent=None, max_cycles=32, cycle_fn=cycle):
    """Refill independent lanes without waiting for the slowest goal.

    A watchdog-owned worker stops scheduling if its parent exits. A one-shot
    invocation runs a bounded burst and exits when no work is ready.
    """
    pending = set()
    count = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        while parent is None or os.getppid() == parent:
            config = read_config(path)
            capacity = config.get("maxConcurrent", 1)
            while len(pending) < capacity and (parent is not None or count < max_cycles):
                pending.add(pool.submit(cycle_fn, path))
                count += 1
            if not pending:
                return
            done, pending = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
            if not done:
                continue
            results = [f.result() for f in done]
            # Idle lanes are retried promptly while a different goal is slow.
            idle = all(r["state"] in ("idle", "busy", "configuration_changed") for r in results)
            if idle and parent is None and not pending:
                return
            if idle or any(r["state"] != "action_processed" for r in results):
                time.sleep(1)
            if parent is None and count >= max_cycles and not pending:
                return


_child = None


def wake_from_watchdog():
    """Start a short-lived worker without blocking other watchdog lines."""
    global _child
    path = os.environ.get("CONSOLE_GOAL_AUTORUN_CONFIG")
    if not path:
        return "disabled"
    if _child is not None and _child.poll() is None:
        return "worker_running"
    if not Path(path).is_absolute() or not Path(path).is_file():
        return "configuration_unavailable"
    previous_exit = _child.poll() if _child is not None else None
    command = [sys.executable, str(Path(__file__).resolve()), "serve", path]
    if "--watch" in sys.argv:
        command.extend(["--parent", str(os.getpid())])
    _child = subprocess.Popen(command,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "worker_spawned" if previous_exit in (None, 0) else "worker_spawned_after_error"


def activate_plan(path, request_id, proposal_digest, *, auto_review=False, repair_limit=0, replan_limit=0, delegation=None, delegation_guard=None):
    """Apply an explicitly accepted proposal and enroll it in the existing wakeup config.

    Two durable commits, not a cross-file transaction. A failed enrollment leaves
    the created goal intact and inactive for automatic wakeup; retry the exact
    proposal to finish enrollment. Never call a model here.
    """
    import goal_planner
    import goal_runner as gr
    from channel_tasks import ChannelTasks
    if (not isinstance(request_id, str) or not request_id
            or not isinstance(proposal_digest, str) or len(proposal_digest) != 64
            or any(c not in "0123456789abcdef" for c in proposal_digest)
            or type(auto_review) is not bool or type(repair_limit) is not int
            or not 0 <= repair_limit <= 3
            or type(replan_limit) is not int or not 0 <= replan_limit <= 3):
        raise ValueError("explicit proposal and valid review policy required")
    path = Path(path).resolve()
    config = read_config(path)
    # Check the exact approval before creating tasks. Never plan here.
    if delegation is not None and (not auto_review or replan_limit
                                   or repair_limit != delegation.get("repairLimit", 0) or not delegation_guard()):
        raise ValueError("invalid delegation")
    result = goal_planner.apply(config["db"], config["dataDir"], request_id, proposal_digest,
                                **(dict(delegation=delegation, delegation_guard=delegation_guard, config_path=path) if delegation is not None else {}))
    goal_id = result["goalId"]
    with worker_lock(str(path) + ".worker.lock"):
        snapshot = JsonSnapshot(path)
        current, revision = snapshot.read()
        if current != config or read_config(path) != current:
            return {"state": "enrollment_pending", "goalId": goal_id, "reason": "configuration_changed"}
        store = ChannelTasks(current["db"])
        root, goal, _ = gr.load_goal(store, goal_id)
        if (root["state"] not in ("queued", "waiting")
                or goal["contract"]["expiresAt"] <= time.time()
                or goal["contract"]["requestId"] != request_id
                or goal["digest"] != proposal_digest):
            return {"state": "enrollment_pending", "goalId": goal_id, "reason": "goal_not_active_or_plan_changed"}
        try:
            store._require_unblocked_ancestry(root)
        except Exception:
            return {"state": "enrollment_pending", "goalId": goal_id, "reason": "goal_blocked"}
        row = {"id": goal_id, "authorizationDigest": authorization_digest(current["db"], root),
               "autoReview": auto_review, "repairLimit": repair_limit}
        if delegation is not None:
            from delegated_goal import live
            row.update(delegation=delegation, approvedPlan=proposal_digest)
            if not delegation_guard() or not live(current, row, root):
                return {"state": "enrollment_pending", "goalId": goal_id, "reason": "delegation_changed"}
        if replan_limit:
            row["replanLimit"] = replan_limit
        old = next((r for r in current["goals"] if r["id"] == goal_id), None)
        if old is not None:
            if {k: v for k, v in queue.authority_row(old).items() if k != "enrollmentId"} != row:
                return {"state": "enrollment_pending", "goalId": goal_id, "reason": "existing_policy_differs"}
        else:
            if len(current["goals"]) >= 100:
                return {"state": "enrollment_pending", "goalId": goal_id, "reason": "enrollment_limit"}
            row["enrollmentId"] = uuid.uuid4().hex
            current["goals"].append(row)
            try:
                snapshot.commit(revision, current)
            except (OSError, ValueError, RuntimeError):
                return {"state": "enrollment_pending", "goalId": goal_id, "reason": "configuration_write_failed"}
            except Exception:
                return {"state": "enrollment_pending", "goalId": goal_id, "reason": "configuration_conflict"}
        return {"state": "enrolled", "goalId": goal_id, "autoReview": auto_review,
                "repairLimit": repair_limit, "modelCallIssued": False}


def main():
    from goal_wakeup_cli import parse
    a = parse(__doc__)
    if a.command == "digest":
        from channel_tasks import ChannelTasks
        print(authorization_digest(a.db, ChannelTasks(a.db).get_task(a.goal_id)))
    elif a.command == "activate":
        result = activate_plan(a.config, a.request_id, a.proposal_digest, auto_review=a.auto_review, repair_limit=a.repair_limit, replan_limit=a.replan_limit)
        print(json.dumps(result))
        return 0 if result["state"] == "enrolled" else 1
    elif a.command == "serve":
        serve(a.config, parent=a.parent)
    else:
        print(json.dumps(cycle(a.config)))


if __name__ == "__main__":
    sys.exit(main())
