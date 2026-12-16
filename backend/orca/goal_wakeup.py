"""Opt-in wakeups from the existing watchdog; no second task authority."""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from task_snapshot import JsonSnapshot


def read_config(path):
    raw = json.loads(Path(path).read_text())
    if not isinstance(raw, dict) or set(raw) != {"version", "db", "dataDir", "goals"} or type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("invalid wakeup configuration")
    for key in ("db", "dataDir"):
        if not isinstance(raw[key], str) or not Path(raw[key]).is_absolute():
            raise ValueError("explicit absolute host paths required")
    if not isinstance(raw["goals"], list) or len(raw["goals"]) > 100:
        raise ValueError("invalid goal list")
    seen = set()
    for row in raw["goals"]:
        if (not isinstance(row, dict) or set(row) != {"id", "authorizationDigest", "autoReview", "repairLimit"}
                or not isinstance(row["id"], str) or not row["id"] or row["id"] in seen
                or not isinstance(row["authorizationDigest"], str) or len(row["authorizationDigest"]) != 64
                or any(c not in "0123456789abcdef" for c in row["authorizationDigest"])
                or type(row["autoReview"]) is not bool or type(row["repairLimit"]) is not int
                or not 0 <= row["repairLimit"] <= 3 or (row["repairLimit"] and not row["autoReview"])):
            raise ValueError("invalid explicit goal enrollment")
        seen.add(row["id"])
    return raw


def authorization_digest(db, root):
    contract = root["goalContract"]["contract"]
    data = [str(Path(db).resolve()), root["id"], root["channel_id"], root["goalContract"]["version"],
            {k: v for k, v in contract.items() if k != "steps"}]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def inspect_goal(config, row):
    import goal_runner as gr
    from channel_tasks import ChannelTasks
    import goal_review
    store = ChannelTasks(config["db"])
    root, goal, children = gr.load_goal(store, row["id"])
    if authorization_digest(config["db"], root) != row["authorizationDigest"]:
        return "authorization_changed"
    if root["state"] not in ("queued", "waiting"):
        return root["state"]
    for task in children:
        state = gr.step_state(store, task)
        if state in ("ready", "ready_finalize"):
            return "ready"
        if row["autoReview"] and state == "review_required" and time.time() < goal["contract"]["expiresAt"] and goal_review.due(task):
            return "ready"
        if row["repairLimit"] and state == "paused" and gr.gc.repair_blocker(store, task, row["repairLimit"]) is None:
            return "ready"
    return "waiting"


def advance_goal(config, row):
    import goal_runner as gr
    return gr.tick(config["db"], config["dataDir"], row["id"], limit=1,
                   auto_review=row["autoReview"], repair_limit=row["repairLimit"])


def cycle(path, *, inspect=inspect_goal, advance=advance_goal, clock=time.time):
    """One action across enrolled goals. Persist fairness before dispatch.

    The scheduler state is only wakeup metadata; execution receipts and
    authorization remain in the channel ledger. Never repair missing receipts.
    """
    path = Path(path).resolve()
    fd = os.open(str(path) + ".worker.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"state": "busy"}
        config = read_config(path)
        store = JsonSnapshot(str(path) + ".state.json")
        data, revision = store.read()
        if revision is None:
            data = {"version": 1, "last": {}}
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("last"), dict):
            raise ValueError("invalid wakeup state")
        before = json.dumps(data, sort_keys=True)
        last = data["last"]
        now = clock()
        rows = sorted(config["goals"], key=lambda r: (last.get(r["id"], {}).get("at", 0), r["id"]))
        for row in rows:
            tid = row["id"]
            prior = last.get(tid, {})
            if prior.get("retryAt", 0) > now:
                continue
            try:
                state = inspect(config, row)
            except Exception:
                state = "inspection_error"
            if state != "ready":
                last[tid] = {"at": now, "retryAt": now + 30, "state": state}
                continue
            # Re-read explicit enrollment immediately before handing off.
            if read_config(path) != config:
                return {"state": "configuration_changed"}
            last[tid] = {"at": now, "retryAt": now + 60, "state": "dispatched"}
            revision = store.commit(revision, data)
            try:
                result = advance(config, row)
                state = "action_processed" if result.get("actions") and not any(a.get("state") in ("requires_recheck", "stale_receipt") for a in result["actions"]) else "recheck"
            except Exception:
                state = "execution_error"
            last[tid] = {"at": now, "retryAt": clock() + (5 if state == "action_processed" else 60), "state": state}
            store.commit(revision, data)
            return {"state": state, "goalId": tid}
        # Prune metadata for withdrawn enrollments, never task history.
        data["last"] = {r["id"]: last[r["id"]] for r in rows if r["id"] in last}
        if json.dumps(data, sort_keys=True) != before:
            store.commit(revision, data)
        return {"state": "idle"}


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
    _child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "cycle", path],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "worker_spawned" if previous_exit in (None, 0) else "worker_spawned_after_error"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("cycle")
    c.add_argument("config")
    d = sub.add_parser("digest")
    d.add_argument("db")
    d.add_argument("goal_id")
    a = parser.parse_args()
    if a.command == "digest":
        from channel_tasks import ChannelTasks
        print(authorization_digest(a.db, ChannelTasks(a.db).get_task(a.goal_id)))
    else:
        print(json.dumps(cycle(a.config)))


if __name__ == "__main__":
    main()
