"""Gather one snapshot for console-core. A plan can narrow, never grant, authority."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import subprocess
import time
import uuid


def validate(policy):
    bounds = {"perSeat": (1, 20), "reserveMiB": (512, 65536), "workerMiB": (64, 65536)}
    if (not isinstance(policy, dict) or policy.keys() != bounds.keys()
            or any(type(policy[k]) is not int or not lo <= policy[k] <= hi
                   for k, (lo, hi) in bounds.items())):
        raise ValueError("invalid elastic policy")
    return policy


def available_mib(proc=Path("/proc"), cgroup=Path("/sys/fs/cgroup")):
    """Linux host availability bounded by cgroup v2 ancestors; unknown means wait."""
    try:
        line = next(s for s in (proc / "meminfo").read_text().splitlines()
                    if s.startswith("MemAvailable:"))
        available = int(line.split()[1]) * 1024
        group = next(s[3:] for s in (proc / "self/cgroup").read_text().splitlines()
                     if s.startswith("0::"))
        current = (cgroup / group.lstrip("/")).resolve()
        if not current.is_relative_to(cgroup) or not current.is_dir():
            return 0
        while True:
            for name in ("memory.max", "memory.high"):
                path = current / name
                if current == cgroup and not path.exists():
                    continue  # unbounded root hierarchy
                ceiling = path.read_text().strip()
                if ceiling != "max":
                    available = min(available, int(ceiling) - int((current / "memory.current").read_text()))
            if current == cgroup:
                return max(0, available // 1048576)
            current = current.parent
    except (OSError, ValueError, IndexError, StopIteration):
        return 0


_ROUTE_CODES = tuple(tuple(f"{tier}{pool:02x}" for pool in range(256)) for tier in (0, 1))


def pack_routes(rows):
    """Encode one tier digit and two hexadecimal pool digits per candidate."""
    packed = []
    for seat, deps, options in rows:
        codes = []
        for pool, tier in options:
            if type(pool) is not int or not 0 <= pool <= 255 or type(tier) is not int or tier not in (0, 1):
                raise ValueError("invalid elastic route")
            codes.append(_ROUTE_CODES[tier][pool])
        packed.append([seat, deps, "".join(codes)])
    return packed


def solve(binary, rows, limit, policy, available, *, capacities=None):
    """Protocol v1: [capacity, perSeat, available, reserve, worker, rows].
    Each row contains [seat index, dependency indices, [[pool index, tier], ...]].
    """
    validate(policy)
    per = policy["perSeat"]
    if capacities is not None:
        if (not isinstance(capacities, list) or any(type(v) is not int or not 0 <= v <= per for v in capacities)
                or {row[0] for row in rows} != set(range(len(capacities)))):
            raise ValueError("invalid remaining seat capacities")
        if any(v != per for v in capacities):
            per = capacities
    request = [limit, per, available, policy["reserveMiB"], policy["workerMiB"], pack_routes(rows)]
    try:
        result = subprocess.run([str(binary), "elastic-plan", "--stdin"],
                                input=json.dumps(request, separators=(",", ":")), capture_output=True,
                                text=True, timeout=2, check=True, env={"PATH": os.getenv("PATH", "")})
        pairs = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("elastic planner unavailable") from exc
    bound = min(limit, max(0, available - policy["reserveMiB"]) // policy["workerMiB"])
    if not isinstance(pairs, list) or len(pairs) > bound:
        raise ValueError("invalid elastic plan size")
    tasks, pools, counts = set(), set(), {}
    for pair in pairs:
        if (not isinstance(pair, list) or len(pair) != 2 or any(type(i) is not int for i in pair)):
            raise ValueError("invalid elastic plan shape")
        i, p = pair
        if (not 0 <= i < len(rows) or i in tasks or p in pools
                or not any(k == p for k, _ in rows[i][2])):
            raise ValueError("invalid elastic assignment")
        seat = rows[i][0]
        counts[seat] = counts.get(seat, 0) + 1
        if counts[seat] > (capacities[seat] if capacities is not None else policy["perSeat"]):
            raise ValueError("elastic seat limit exceeded")
        tasks.add(i)
        pools.add(p)
    return pairs


def pool_open(root, pool):
    try:
        until = json.loads((Path(root) / "resource-pools" / (pool + ".json")).read_text())["until"]
        return type(until) in (int, float) and 0 <= until <= time.time()
    except FileNotFoundError:
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def select(root, loaded, ready, limit, policy, allow_subscription, runtime, config):
    _, goal, children = loaded
    _, registry, index, revision = config.snapshot(root, runtime)
    pool = registry["agentPool"]
    cap = max(0, min(limit, pool["maxConcurrent"], goal["contract"]["maxDispatches"] - goal["dispatchCount"]))
    directory = Path(root) / "elastic-capacity"
    with runtime.lock(directory / "allocate.lock"):
        live = _active(directory, runtime)
    memory = _headroom(live, policy)
    if not cap:
        return [], "capacity_or_dispatch_limit"
    if memory < policy["reserveMiB"] + policy["workerMiB"]:
        return [], "memory_pressure"
    required = {"text", "image"} if goal["contract"].get("images") else {"text"}
    ids = {t["id"]: i for i, t in enumerate(children)}
    seats, pools, routes, rows, usable = {}, {}, {}, [], {}
    quota = None

    def choices(owner, effort):
        nonlocal quota
        bindings = [b for b in registry["seats"][owner]["bindings"] if b in pool["bindings"]]
        candidates = {}
        if not _seat_remaining(live, policy, owner):
            return candidates
        for b in runtime.goal_bindings(bindings, index, allow_subscription):
            if config.binding_problem(b, index):
                continue
            src = index[b["sourceId"]]
            model = src["models"][b["model"]]
            if not required.issubset(model["capabilities"]):
                continue
            order = model["effortOrder"]
            if effort not in ("min", "max") and effort not in order[order.index(b["minEffort"]):order.index(b["maxEffort"])+1]:
                continue
            name = src["quotaPool"]
            if name not in usable:
                usable[name] = pool_open(root, name) and not any(r["pool"] == name for r in live)
            if not usable[name]:
                continue
            if src.get("quotaProvider"):
                if quota is None:
                    quota = runtime.qe.read_json(Path(root) / "quota-live.json")
                if runtime.qe.route_evidence(quota, src["quotaProvider"], b["model"])["status"] != "quota_ok":
                    continue
            p = pools.setdefault(name, len(pools))
            tier = int(src["funding"] != "free")
            if p not in candidates or tier < candidates[p][0]:
                candidates[p] = (tier, b)
        return candidates

    for t in children:
        owner = t["owner"]
        step = t["goalStep"]
        key = (owner, step["effort"])
        if t["id"] in ready and key not in routes:
            routes[key] = choices(*key)
        edges = [[p, v[0]] for p, v in routes[key].items()] if t["id"] in ready else []
        rows.append([seats.setdefault(owner, len(seats)), [ids[d] for d in step["dependencyIds"]], edges])
    if not pools:
        return [], "no_eligible_pool"
    remaining = [_seat_remaining(live, policy, owner) for owner in seats]
    pairs = solve(runtime.org._console_core_bin(), rows, cap, policy, memory, capacities=remaining)
    selected = []
    for i, p in pairs:
        t = children[i]
        binding = routes[t["owner"], t["goalStep"]["effort"]][p][1]
        selected.append((t, revision, binding, index[binding["sourceId"]]["quotaPool"]))
    return selected, None if selected else "no_assignment"


def _active(directory, runtime):
    """Called under the allocation lock. The OS releases dead workers' leases."""
    live = []
    for path in directory.glob("*.lease"):
        try:
            with runtime.lock(path, nonblocking=True):
                path.unlink()
        except BlockingIOError:
            live.append(json.loads(path.read_text()))
    return live


def _headroom(live, policy):
    # Conservative during startup: clients may not yet have allocated their RSS.
    reserve = max([policy["reserveMiB"]] + [row["reserveMiB"] for row in live])
    return max(0, available_mib() - sum(row["workerMiB"] for row in live)
               - reserve + policy["reserveMiB"])


def _seat_remaining(live, policy, owner):
    siblings = [row for row in live if row["owner"] == owner]
    ceiling = min([policy["perSeat"]] + [row["perSeat"] for row in siblings])
    return max(0, ceiling - len(siblings))


@contextmanager
def reserve(root, runtime, owner, pool, policy):
    """Serialize admission across goals sharing one resource directory, never I/O to models."""
    directory = Path(root) / "elastic-capacity"
    with ExitStack() as held:
        with runtime.lock(directory / "allocate.lock"):
            live = _active(directory, runtime)
            if pool is not None and any(row["pool"] == pool for row in live):
                reason = "pool_reserved"
            elif not _seat_remaining(live, policy, owner):
                reason = "seat_capacity"
            elif _headroom(live, policy) < policy["reserveMiB"] + policy["workerMiB"]:
                reason = "memory_pressure"
            elif pool is not None and not pool_open(root, pool):
                reason = "pool_unavailable"
            else:
                reason = None
                path = directory / (uuid.uuid4().hex + ".lease")
                held.enter_context(runtime.lock(path, nonblocking=True))
                path.write_text(json.dumps(dict(policy, owner=owner, pool=pool)))
        yield reason


def validate_wakeup_limits(raw):
    if type(raw.get("maxConcurrent", 1)) is not int or not 1 <= raw.get("maxConcurrent", 1) <= 4:
        raise ValueError("maxConcurrent must be 1–4")
    if "elastic" in raw:
        validate(raw["elastic"])
    ceiling = 20 if "elastic" in raw else 4
    lanes = raw.get("stepParallelism", 1)
    if type(lanes) is not int or lanes < 1 or raw.get("maxConcurrent", 1) * lanes > ceiling:
        raise ValueError(f"total configured lanes must be 1–{ceiling}")

def guarded_call(policy, root, seat, operation, *args, **kwargs):
    """Review and replanning keep their independent route and quota locks."""
    if policy is None:
        return operation(*args, **kwargs)
    import model_resources
    with reserve(root, model_resources, seat, None, policy) as reason:
        if reason:
            return dict(state="resource_waiting", attempted=False, claimIssued=False, reason=reason)
        return operation(*args, **kwargs)
