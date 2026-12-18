"""Opt-in wakeups from the existing watchdog; no second task authority."""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path

from task_snapshot import JsonSnapshot


def read_config(path):
    raw = json.loads(Path(path).read_text())
    if not isinstance(raw, dict) or not {"version", "db", "dataDir", "goals"} <= set(raw) <= {"version", "db", "dataDir", "goals", "maxConcurrent", "stepParallelism"} or type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("invalid wakeup configuration")
    if type(raw.get("maxConcurrent", 1)) is not int or not 1 <= raw.get("maxConcurrent", 1) <= 4:
        raise ValueError("maxConcurrent must be 1–4")
    if type(raw.get("stepParallelism", 1)) is not int or not 1 <= raw.get("stepParallelism", 1) <= 4 or raw.get("maxConcurrent", 1) * raw.get("stepParallelism", 1) > 4:
        raise ValueError("stepParallelism must be 1–4; total configured lanes at most 4")
    for key in ("db", "dataDir"):
        if not isinstance(raw[key], str) or not Path(raw[key]).is_absolute():
            raise ValueError("explicit absolute host paths required")
    if not isinstance(raw["goals"], list) or len(raw["goals"]) > 100:
        raise ValueError("invalid goal list")
    seen = set()
    for row in raw["goals"]:
        if (not isinstance(row, dict) or not {"id", "authorizationDigest", "autoReview", "repairLimit"} <= set(row) <= {"id", "authorizationDigest", "autoReview", "repairLimit", "replanLimit", "engineering", "attachments"}
                or not isinstance(row["id"], str) or not row["id"] or row["id"] in seen
                or not isinstance(row["authorizationDigest"], str) or len(row["authorizationDigest"]) != 64
                or any(c not in "0123456789abcdef" for c in row["authorizationDigest"])
                or type(row["autoReview"]) is not bool or type(row["repairLimit"]) is not int
                or not 0 <= row["repairLimit"] <= 3
                or type(row.get("replanLimit", 0)) is not int or not 0 <= row.get("replanLimit", 0) <= 3):
            raise ValueError("invalid explicit goal enrollment")
        if "engineering" in row:
            from goal_engineering import validate
            validate(row["engineering"])
        if "attachments" in row:
            from seat_files import artifact_root, validate as validate_attachments
            validate_attachments(row["attachments"], artifact_root(raw["dataDir"]))
        seen.add(row["id"])
    return raw


def enrollment_matches(current, expected, row):
    """Fence the selected goal and shared scheduler policy, not unrelated goals.

    Adding/removing another independent goal must not cancel an already
    authorized preflight. The selected enrollment, host paths and concurrency
    policy must still match exactly.
    """
    if not isinstance(current, dict):
        return False
    if {k: v for k, v in current.items() if k != "goals"} != {
            k: v for k, v in expected.items() if k != "goals"}:
        return False
    return next((r for r in current.get("goals", []) if r.get("id") == row["id"]), None) == row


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
        store = ChannelTasks(config["db"])
    root, goal, children = gr.load_goal(store, row["id"])
    if authorization_digest(config["db"], root) != row["authorizationDigest"]:
        return "authorization_changed"
    if root["state"] not in ("queued", "waiting"):
        return root["state"]
    if "engineering" in row:
        from goal_engineering import pending_tasks
        if pending_tasks(store, root, goal, children, row["engineering"], gr.step_state):
            return "ready"
    for task in children:
        manual_pending = task.get("manualRepairAwaitingDispatch", False)
        if type(manual_pending) is not bool:
            return "inspection_error"
        if manual_pending:
            continue
        state = gr.step_state(store, task)
        if state in ("ready", "ready_finalize", "ready_recover"):
            return "ready"
        if row["autoReview"] and state == "review_required" and time.time() < goal["contract"]["expiresAt"] and goal_review.due(task):
            return "ready"
        if row["autoReview"] and row["repairLimit"] and state == "paused" and gr.gc.repair_blocker(store, task, row["repairLimit"]) is None:
            return "ready"
    if row.get("replanLimit", 0):
        from goal_replan_policy import due
        if due(store, root, goal, children, row["replanLimit"], gr.gc):
            return "ready"
    return "waiting"


def inspection_stamp(config, row):
    """Cheap change hint; never used as authorization or receipt evidence."""
    root = Path(config["dataDir"])
    files = (Path(config["db"]), root / "organization.json", root / "model-sources.json",
             root / "quota-live.json")
    stamp = []
    for path in files:
        try:
            st = path.stat()
            stamp.append([st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns])
        except OSError:
            stamp.append(None)
    return [stamp, row["authorizationDigest"], row["autoReview"], row["repairLimit"], row.get("replanLimit", 0), row.get("engineering")]


def advance_goal(config, row, *, config_path=None, manual_repair_dispatch=False):
    import goal_runner as gr
    if "engineering" in row and config_path is not None:
        from goal_engineering import advance
        result = advance(config, row, config_path, read_config, authorization_digest)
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
            result = goal_planner.replan(config["db"], config["dataDir"], row["id"], REASON, automatic_guard=guard)
            return {"actions": [{"action": "replan_proposal", "state": result["state"] if result["state"] == "proposal_ready" else "requires_recheck"}]}
        if not enrollment_matches(read_config(config_path), config, row):
            return {"actions": [{"action": "replan_proposal", "state": "requires_recheck"}]}

    lanes = config.get("stepParallelism", 1)
    def enrolled():
        from channel_tasks import ChannelTasks
        current = read_config(config_path)
        if not enrollment_matches(current, config, row):
            return False
        root = ChannelTasks(config["db"]).get_task(row["id"])
        return authorization_digest(config["db"], root) == row["authorizationDigest"]
    return gr.tick(config["db"], config["dataDir"], row["id"], limit=lanes,
                   auto_review=row["autoReview"], repair_limit=row["repairLimit"], parallelism=lanes,
                   manual_repair_dispatch=manual_repair_dispatch,
                   **({"authorization_guard": enrolled} if config_path is not None else {}))


@contextmanager
def worker_lock(path, *, nonblocking=False):
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        yield


def load_state(store):
    data, revision = store.read()
    if revision is None:
        data = {"version": 1, "last": {}}
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("last"), dict):
        raise ValueError("invalid wakeup state")
    return data, revision


def take_slot(path, config, held):
    # Count every active slot, including ones above a lowered limit.
    available, busy = None, 0
    for i in range(4):
        probe = ExitStack()
        try:
            probe.enter_context(worker_lock(str(path) + ".slot-" + str(i) + ".lock", nonblocking=True))
        except BlockingIOError:
            probe.close()
            busy += 1
            continue
        if available is None:
            available = probe
            held.callback(probe.close)
        else:
            probe.close()
    return available is not None and busy < config.get("maxConcurrent", 1)


def cycle(path, *, inspect=inspect_goal, advance=advance_goal, clock=time.time):
    """Claim one goal under a short scheduler lock, then execute independently."""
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
                rows = sorted(config["goals"], key=lambda r: (last.get(r["id"], {}).get("at", 0), r["id"]))
                chosen = None
                scan_store = None
                for row in rows:
                    tid = row["id"]
                    prior = last.get(tid, {})
                    stamp = inspection_stamp(config, row)
                    if prior.get("retryAt", 0) > now:
                        # A decision, resume or resource configuration change can
                        # wake a waiting goal early. Never bypass failure backoff.
                        if prior.get("state") not in ("waiting", "paused", "authorization_changed", "resource_waiting") or prior.get("stamp") == stamp:
                            continue
                    goal_lock = str(path) + ".goal-" + hashlib.sha256(tid.encode()).hexdigest() + ".lock"
                    probe = ExitStack()
                    try:
                        probe.enter_context(worker_lock(goal_lock, nonblocking=True))
                    except BlockingIOError:
                        probe.close()
                        continue
                    try:
                        try:
                            if inspect is inspect_goal:
                                if scan_store is None:
                                    from channel_tasks import ChannelTasks
                                    scan_store = ChannelTasks(config["db"])
                                state = inspect(config, row, store=scan_store)
                            else:
                                state = inspect(config, row)
                        except Exception:
                            state = "inspection_error"
                        if state != "ready":
                            last[tid] = {"at": now, "retryAt": now + 30, "state": state, "stamp": stamp}
                            continue
                        if not enrollment_matches(read_config(path), config, row):
                            return {"state": "configuration_changed"}
                        last[tid] = {"at": now, "retryAt": now + 60, "state": "dispatched"}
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
        # Never hold the scheduler metadata lock during model calls.
        try:
            if not enrollment_matches(read_config(path), config, chosen) or inspect(config, chosen) != "ready":
                state = "recheck"
            else:
                result = advance(config, chosen, config_path=path) if advance is advance_goal else advance(config, chosen)
                actions = result.get("actions") or []
                if actions and all(a.get("state") == "resource_waiting" and a.get("claimIssued") is False for a in actions):
                    state = "resource_waiting"
                else:
                    state = "action_processed" if actions and not any(a.get("state") in ("requires_recheck", "stale_receipt") for a in actions) else "recheck"
        except Exception:
            state = "execution_error"
        with worker_lock(lock_path):
            data, revision = load_state(store)
            # Merge latest metadata, not the pre-execution snapshot.
            entry = {"at": now, "retryAt": clock() + (0 if state == "action_processed" else 60), "state": state}
            if state == "resource_waiting":
                entry["stamp"] = stamp  # detect a refresh even if it occurred during preflight
            data["last"][chosen["id"]] = entry
            store.commit(revision, data)
        return {"state": state, "goalId": chosen["id"]}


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


def activate_plan(path, request_id, proposal_digest, *, auto_review=False, repair_limit=0, replan_limit=0):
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
    # Validate the configuration before creating any task. Applying is a local
    # exact-digest operation; never generate a proposal or infer acceptance.
    result = goal_planner.apply(config["db"], config["dataDir"], request_id, proposal_digest)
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
        if replan_limit:
            row["replanLimit"] = replan_limit
        old = next((r for r in current["goals"] if r["id"] == goal_id), None)
        if old is not None:
            if old != row:
                return {"state": "enrollment_pending", "goalId": goal_id, "reason": "existing_policy_differs"}
        else:
            if len(current["goals"]) >= 100:
                return {"state": "enrollment_pending", "goalId": goal_id, "reason": "enrollment_limit"}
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
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("cycle")
    c.add_argument("config")
    w = sub.add_parser("serve")
    w.add_argument("config")
    w.add_argument("--parent", type=int)
    e = sub.add_parser("activate")
    e.add_argument("config")
    e.add_argument("request_id")
    e.add_argument("--proposal-digest", required=True)
    e.add_argument("--auto-review", action="store_true")
    e.add_argument("--repair-limit", type=int, default=0)
    e.add_argument("--replan-limit", type=int, default=0)
    d = sub.add_parser("digest")
    d.add_argument("db")
    d.add_argument("goal_id")
    a = parser.parse_args()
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
