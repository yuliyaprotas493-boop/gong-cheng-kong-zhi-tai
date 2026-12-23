"""Bounded, resumable service of a trusted wakeup file. No extra task database."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from threading import Event, Lock
from pathlib import Path
from time import monotonic

import goal_wakeup as wake
import goal_runner as runner
from channel_tasks import ChannelTasks


def validate_stages(config):
    rows = {r["id"]: r for r in config["goals"]}
    for row in rows.values():
        visited = {row["id"]}
        while "afterGoal" in row:
            key = row["afterGoal"]
            if type(key) is not str or key in visited or key not in rows:
                raise ValueError("missing or cyclic predecessor")
            predecessor = rows[key]
            project = row.get("projectId", row.get("delegation", {}).get("project"))
            other = predecessor.get("projectId", predecessor.get("delegation", {}).get("project"))
            if not project or project != other:
                raise ValueError("stages must share a declared project")
            visited.add(key)
            row = predecessor


def _owner(goal):
    # Fixed grants use the same subject/project digest. Manual plans have
    # no bound principal and may only chain with other manual plans.
    from intent_entry import digest
    if "delegationBinding" in goal:
        binding = goal["delegationBinding"]
        return digest([binding["subject"], binding["project"]])
    return goal.get("intentOwner")


def released(config, row, *, readonly=False):
    """Scheduling order only. No acceptance, data transfer or new authority."""
    from delegated_goal import dispatchable, evidence, live
    import mobile_goal
    validate_stages(config)
    rows = {r["id"]: r for r in config["goals"]}
    if not wake.enrollment_matches(config, config, row):
        return False
    if "afterGoal" not in row:
        return True
    target = ChannelTasks.goal_view(config["db"], row["id"]).get_task(row["id"])
    owner = _owner(target["goalContract"])
    snapshots = {}
    bindings = {}
    while "afterGoal" in row:
        row = rows[row["afterGoal"]]
        store = ChannelTasks.goal_view(config["db"], row["id"])
        loaded = runner.load_goal(store, row["id"])
        root, goal, children = loaded
        if _owner(goal) != owner:
            return False
        if "delegationBinding" in goal:
            bindings.setdefault(goal["delegationBinding"]["config"], []).append(row)
        snapshots[row["id"]] = runner.gc.plan_snapshot(store, root)
        delegated_read = readonly and "delegation" in row
        if (not children or not all(t["state"] == "completed" for t in children)
                or wake.authorization_digest(config["db"], root) != row["authorizationDigest"]
                or not (live(config, row, root, readonly=True) if delegated_read else dispatchable(config, row, root))):
            return False
        if "engineering" in row:
            deliveries = mobile_goal.delivery_rows(row["engineering"], goal, children, store)
            if not deliveries or any(d["state"] != "delivery_recorded" for d in deliveries):
                return False
        if delegated_read:
            proof = evidence(config, row, root, readonly=True)
            if root["state"] == "completed":
                if not proof.get("snapshot") or proof["snapshot"] != goal.get("acceptanceSnapshot"):
                    return False
            elif root["state"] not in ("queued", "waiting") or not proof.get("ready"):
                return False
            continue
        status, _, _ = mobile_goal._status(config, row, store, loaded, True)
        if (status["phase"] not in ("waiting_user_acceptance", "user_accepted")
                or status.get("verified") is False):
            return False
    # A pause, replan or decision can race expensive receipt checks. Use one
    # final ledger view across the chain so unrelated goal writes stay harmless.
    for path, enrolled in bindings.items():
        current = wake.read_config(path)
        if any(not wake.enrollment_matches(current, config, item) for item in enrolled):
            return False
    latest = ChannelTasks.scan_goals(config["db"], snapshots)
    return all(runner.gc.plan_snapshot(latest, latest.get_task(key)) == value
               for key, value in snapshots.items())


def checkpoint(config, row):
    """Ignore unrelated writes and timestamps. Count only durable local changes."""
    store = ChannelTasks.goal_view(config["db"], row["id"])
    root, goal, children = runner.load_goal(store, row["id"])
    return (root["state"], goal["digest"], tuple(
        (t["id"], t["state"], (t.get("textExecution") or {}).get("status"),
         ((t.get("textExecution") or {}).get("autoReview") or {}).get("status"),
         len(t.get("textAttemptHistory", [])), bool(t.get("engineeringDelivery")))
        for t in children))


class Burst:
    def __init__(self, stop, seconds):
        self.deadline = monotonic() + seconds
        self.stop = stop
        self.lock = Lock()
        self.held = set()
        self.progress = 0

    def stopping(self):
        return self.stop.is_set() or monotonic() >= self.deadline

    def skip(self, key):
        with self.lock:
            return self.stopping() or key in self.held

    def advance(self, config, row, path, contenders):
        # Called while the per-goal lock is still held. A sibling cannot
        # pick up the same goal in between a failed action and suppression.
        key = row["id"]
        if self.skip(key):
            return None  # No work started. Do not apply an uncertain-action backoff.
        with self.lock:
            self.held.add(key)
        before = checkpoint(config, row)
        result = wake.advance_goal(config, row, config_path=path, contenders=contenders)
        actions = result.get("actions") or []
        if actions and checkpoint(config, row) != before:
            uncertain = any(
                a.get("state") in ("requires_recheck", "stale_receipt", "reconciliation_required")
                or a.get("receiptStatus") == "reconciliation_required" for a in actions)
            with self.lock:
                self.progress += 1
                if not uncertain:
                    self.held.remove(key)
        elif any(a.get("claimIssued") is not False for a in actions):
            # Avoid publishing a phantom progress epoch in the durable queue.
            return {}
        return result


def run(path, *, limit=128, stop=None, seconds=3600):
    """One finite burst. Re-enter with the same file to continue from the ledger."""
    if type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError("invalid cycle limit")
    if type(seconds) is not int or not 1 <= seconds <= 86400:
        raise ValueError("invalid scheduling duration")
    path = Path(path).resolve()
    burst = Burst(stop or Event(), seconds)
    pending, count, results = set(), 0, {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            config = wake.read_config(path)
            capacity = min(len(config["goals"]), config.get("maxConcurrent", 1))
            while not burst.stopping() and len(pending) < capacity and count < limit:
                pending.add(pool.submit(wake.cycle, path, burst=burst))
                count += 1
            if not pending:
                break
            selected = False
            # Empty lanes remain parked until an active goal yields work.
            # Otherwise two idle scans can continuously wake each other.
            while pending and not selected:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    result = future.result()
                    if "goalId" in result:
                        selected = True
                        results[result["goalId"]] = result
            if not selected:
                break
    state = ("interrupted" if burst.stop.is_set() else "deadline" if burst.stopping()
             else "limit" if count == limit
             else "quiescent")
    return dict(state=state, cycles=count, progress=burst.progress, last=results)
