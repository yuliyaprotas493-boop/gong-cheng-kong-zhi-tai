"""Durable wakeup order and bounded retry hints. No model or task authority."""
from contextlib import ExitStack, contextmanager
import fcntl
import os
from pathlib import Path

def inspection_stamp(config, row):
    """Cheap change hint; never used as authorization or receipt evidence."""
    root = Path(config["dataDir"])
    files = (Path(config["db"]), root / "organization.json", root / "model-sources.json",
             root / "quota-live.json", root / "spend-account" / "account.sqlite3")
    stamp = []
    for path in files:
        try:
            st = path.stat()
            stamp.append([st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns])
        except OSError:
            stamp.append(None)
    return [stamp, config.get("organization"), row.get("projectId"), row.get("organizationGroups"), row.get("enrollmentId"), config.get("elastic"), config.get("stepParallelism"), row["authorizationDigest"], row["autoReview"], row["repairLimit"], row.get("replanLimit", 0), row.get("engineering")]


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


# Only allowlisted local reasons enter durable state. A provider response
# or exception can include credentials, customer text, or private paths.
_TRANSIENT = {"organization_waiting", "agent_capacity", "seat_capacity", "pool_reserved", "pool_unavailable", "memory_pressure"}
_KNOWN = _TRANSIENT | {"no_eligible_pool", "no_assignment", "configuration_changed",
                       "capacity_or_dispatch_limit", "budget_unavailable", "budget_exhausted", "budget_unpriced"}


def order(last, tid):
    row = last.get(tid, {})
    return row.get("turn", 0), row.get("at", 0), tid


def due(prior, stamp, now, data):
    if prior.get("retryAt", 0) <= now:
        return True
    state = prior.get("state")
    if state == "resource_waiting":
        if prior.get("reason") in _TRANSIENT and prior.get("epoch") != data.get("epoch", 0):
            return True
        old = prior.get("stamp")
        if isinstance(old, list) and old and isinstance(old[0], list):
            # Other goals mutate the shared ledger. Only a policy or resource
            # update should bypass resource retry timers.
            return old[0][1:] != stamp[0][1:] or old[1:] != stamp[1:]
        return True
    return state in ("waiting", "paused", "authorization_changed") and prior.get("stamp") != stamp


def contenders(config, last, now):
    """Count plausible competitors without re-reading all goal graphs under lock."""
    if "elastic" not in config:
        return 1
    count = 0
    for row in config["goals"]:
        prior = last.get(row["id"], {})
        if prior.get("retryAt", 0) <= now or prior.get("state") == "dispatched":
            count += 1
    return max(1, min(count, config.get("maxConcurrent", 1)))


def start(data, tid, prior, now):
    turn = data["turn"] = data.get("turn", 0) + 1
    data["last"][tid] = {"at": now, "retryAt": now + 60, "state": "dispatched",
                         "turn": turn}
    return turn, prior, now, data.get("epoch", 0)


def finish(data, state, receipt, stamp, actions, now):
    turn, prior, at, epoch = receipt
    entry = dict(at=at, retryAt=now + 60, state=state, turn=turn)
    if state == "action_processed":
        # A goal that waited during this call keeps its place ahead of the
        # just-served goal. Even indefinitely blocked waiters rotate on misses.
        entry["turn"] = data["turn"] = data["turn"] + 1
        entry["retryAt"] = now
        data["epoch"] = data.get("epoch", 0) + 1
    if state == "resource_waiting":
        reason = actions[0].get("reason")
        if not isinstance(reason, str) or reason not in _KNOWN:
            reason = "resource_unavailable"
        misses = 1 if prior.get("reason") != reason else min(prior.get("misses", 0) + 1, 7)
        base, cap = (1, 8) if reason in _TRANSIENT else (5, 60)
        entry.update(reason=reason, stamp=stamp, misses=misses,
                     epoch=epoch, retryAt=now + min(cap, base << (misses - 1)))
    return entry


def inspect_candidate(config, row, inspect, default, scanned, stamp):
    """Share one bounded read across eligible goals, never across execution."""
    try:
        if inspect is not default:
            return scanned, inspect(config, row)
        # Never store an older inspection together with a newer wake stamp.
        # A change racing the read will be observed at the next stamp.
        ledger = stamp[0][0]
        if scanned is None or ledger is None or scanned[0] != ledger:
            scanned = None
            from channel_tasks import ChannelTasks
            rows = config["goals"]
            # Replanning also needs the separate goalReplanning table.
            if any(r.get("replanLimit") for r in rows):
                view = ChannelTasks(config["db"])
            elif len(rows) == 1 and "elastic" in config:
                from channel_tasks_window import inspect_for_tick
                view = inspect_for_tick(ChannelTasks, config["db"], row["id"])
            else:
                view = ChannelTasks.scan_goals(config["db"], (r["id"] for r in rows))
            scanned = ledger, view
        return scanned, inspect(config, row, store=scanned[1])
    except MemoryError:
        return None, "memory_pressure"
    except Exception:
        return scanned, "inspection_error"


def defer_inspection(store, revision, data, config, tid, prior, now, stamp):
    """No claim or model invocation exists when a queue scan runs out of memory."""
    receipt = (data.get("turn", 0), prior, now, data.get("epoch", 0))
    result = {"state": "resource_waiting", "reason": "memory_pressure", "goalId": tid}
    entry = finish(data, result["state"], receipt, stamp, [result], now)
    last = data["last"]
    last[tid] = entry
    data["last"] = {r["id"]: last[r["id"]] for r in config["goals"] if r["id"] in last}
    store.commit(revision, data)
    return {**result, "retryAt": entry["retryAt"]}


def projects_for(config):
    """Only trusted enrollment metadata can provide project and accepted cost hints."""
    enabled = config.get("organization", False)
    if type(enabled) is not bool:
        raise ValueError("explicit organization flag required")
    hints = {}
    for row in config["goals"]:
        if "organizationGroups" in row:
            from organization_policy import parse
            if not enabled:
                raise ValueError("organization groups require explicit organization")
            parse(row["organizationGroups"])
        delegated = row.get("delegation", {}).get("project")
        project = row.get("projectId", delegated or row["id"])
        cost = row.get("acceptedCostMicros", 0)
        if (type(project) is not str or not project.strip() or delegated and project != delegated
                or type(cost) is not int or not 0 <= cost < 2**64):
            raise ValueError("invalid project hints")
        hints[row["id"]] = (project, cost)
    return hints if enabled and hints else None


def ranked(rows, last, projects, history=None):
    """Optional trusted scheduling hints. Never changes eligibility or enrollment."""
    if projects is None or len(rows) < 2:
        return sorted(rows, key=lambda r: order(last, r["id"]))
    import json
    import subprocess
    import model_resources as mr

    dense, batch = {}, []
    for row in rows:
        tid = row["id"]
        project, cost = projects[tid]
        turn = last.get(tid, {}).get("turn", 0)
        if (type(project) is not str or not project.strip()
                or any(type(v) is not int or not 0 <= v < 2**64 for v in (cost, turn))):
            raise ValueError("invalid project scheduling hints")
        batch.append([dense.setdefault(project, len(dense)), str(turn), str(cost)])
    # Feed the project's carried turn to its last sibling in the Rust
    # ordering. This preserves the relative order of that project's goals.
    holders = {}
    for i, (project, turn, cost) in enumerate(batch):
        holders[project] = max(holders.get(project, ()), (int(turn), int(cost), i))
    for name, project in dense.items():
        served = (history or {}).get(_project_key(name), 0)
        turn, _, i = holders[project]
        batch[i][1] = str(max(turn, served))
    result = subprocess.run([str(mr.org._console_core_bin()), "project-order", "--stdin"],
                            input=json.dumps(batch), text=True, capture_output=True, check=True,
                            timeout=2, env={"PATH": os.getenv("PATH", "")})
    indices = json.loads(result.stdout)
    if (type(indices) is not list or any(type(i) is not int for i in indices)
            or sorted(indices) != list(range(len(rows)))):
        raise ValueError("invalid project order")
    return [rows[i] for i in indices]


def authority_row(row):
    """Scheduling cost is mutable and grants no rights."""
    return {k: v for k, v in row.items() if k != "acceptedCostMicros"}


def enrollment_matches(current, expected, row):
    """Fence selected goal authority and shared scheduler policy."""
    if not isinstance(current, dict):
        return False
    if {k: v for k, v in current.items() if k != "goals"} != {
            k: v for k, v in expected.items() if k != "goals"}:
        return False
    found = next((r for r in current.get("goals", []) if r.get("id") == row["id"]), None)
    return found is not None and authority_row(found) == authority_row(row)


def note_turn(data, projects, tid, turn):
    if projects:
        # Keep service history across replacement of a project's last goal.
        # No project text enters the state file. Retain only active projects.
        previous = data.get("projectTurns", {})
        turns = {_project_key(name): previous.get(_project_key(name), 0)
                 for name, _ in projects.values()}
        key = _project_key(projects[tid][0])
        turns[key] = max(turns[key], turn)
        data["projectTurns"] = turns


def _project_key(name):
    import hashlib
    return hashlib.sha256(name.encode()).hexdigest()
