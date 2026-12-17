"""One enrolled goal per restricted SSH key. No listener or shell evaluation."""
import json
import os
from pathlib import Path
import sys
import time

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "channels"), str(BACKEND / "orca")]
import goal_runner as runner
import goal_wakeup as wake
from channel_tasks import ChannelTasks


def execute(path, goal_id, digest, command):
    if not Path(path).is_absolute():
        raise ValueError
    config = wake.read_config(path)
    row = next(r for r in config["goals"] if r["id"] == goal_id)
    if row["authorizationDigest"] != digest or not Path(config["db"]).is_file():
        raise ValueError
    store = ChannelTasks(config["db"])
    root, goal, children = runner.load_goal(store, goal_id)
    if wake.authorization_digest(config["db"], root) != digest:
        raise ValueError
    if command != "status":
        action, revision = command.split(" ")
        if revision != str(root["revision"]) or wake.read_config(path) != config:
            raise ValueError
        if action == "pause" and root["state"] in ("queued", "waiting"):
            store.pause(goal_id, expected_revision=root["revision"])
        elif action == "resume" and root["state"] == "paused":
            # Ledger resume traverses the branch. Never revive a blocked child.
            if time.time() >= goal["contract"]["expiresAt"] or any(
                    t["id"] != goal_id and t["state"] not in ("completed", "queued", "cancelled")
                    for t in store.branch_of(goal_id)):
                raise ValueError
            store.resume(goal_id, expected_revision=root["revision"])
        else:
            raise ValueError
        root, goal, children = runner.load_goal(store, goal_id)
    report = runner.snapshot_status(store, goal_id, (root, goal, children))
    departments = {}
    for step in report["steps"]:
        label = runner.mr.org.SEATS[step["seat"]][0]
        departments.setdefault(label, []).append(step["state"])
    return {"phase": report["phase"], "revision": root["revision"],
            "departments": departments, "dispatchCount": report["dispatchCount"],
            "remoteStopVerified": False}


if __name__ == "__main__":
    try:
        result = execute(*sys.argv[1:], os.environ["SSH_ORIGINAL_COMMAND"])
    except Exception:
        print('{"error":"unconfirmed_refresh_status"}')
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False))
