"""Gather one snapshot for console-core. A plan can narrow, never grant, authority."""
from contextlib import contextmanager, ExitStack
import hashlib
import json
import re
import os
from pathlib import Path
import subprocess
import time
import uuid

import spend_account
import worker_memory
import pool_capacity

from elastic_host import Admission, active as _active, available_mib, occupied, resource_stamp


def validate(policy):
    bounds = {"perSeat": (1, 20), "reserveMiB": (512, 65536), "workerMiB": (64, 65536)}
    if isinstance(policy, dict) and "maxWorkers" in policy:
        bounds["maxWorkers"] = (1, 50)
        bounds["perSeat"] = (1, 50)
    if (not isinstance(policy, dict) or policy.keys() - {"poolSlots"} != bounds.keys()
            or any(type(policy[k]) is not int or not lo <= policy[k] <= hi
                   for k, (lo, hi) in bounds.items())):
        raise ValueError("invalid elastic policy")
    slots = policy.get("poolSlots", {})
    if (not isinstance(slots, dict) or len(slots) > 256 or any(
            not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name)
            or type(n) is not int or not 1 <= n <= policy.get("maxWorkers", 20)
            for name, n in slots.items())):
        raise ValueError("invalid per-pool capacity")
    if policy["perSeat"] > policy.get("maxWorkers", 20):
        raise ValueError("per-seat capacity exceeds global worker limit")
    return policy


def _ceiling(policy, live):
    return min([policy.get("maxWorkers", 20)] + [r.get("maxWorkers", 20) for r in live])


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


def solve(binary, rows, limit, policy, available, *, capacities=None, capacity=None, budget=None, pool_slots=None):
    """Capacity is a limit or [limit, pool ceiling, occupied, competitors].
    Each row contains [seat index, dependency indices, [[pool index, tier], ...]].
    """
    validate(policy)
    if type(limit) is not int or not 0 <= limit <= 50:
        raise ValueError("invalid elastic wave limit")
    limit = min(limit, policy.get("maxWorkers", 20))
    per = policy["perSeat"]
    if capacities is not None:
        if (not isinstance(capacities, list) or any(type(v) is not int or not 0 <= v <= per for v in capacities)
                or {row[0] for row in rows} != set(range(len(capacities)))):
            raise ValueError("invalid remaining seat capacities")
        if any(v != per for v in capacities):
            per = capacities
    request = [limit if capacity is None else [limit, *capacity], per, available, policy["reserveMiB"], policy["workerMiB"], pack_routes(rows)]
    if pool_slots is not None:
        pool_count = max((p for _, _, edges in rows for p, _ in edges), default=-1) + 1
        if (capacity is None or not isinstance(pool_slots, list) or len(pool_slots) != pool_count
                or any(type(n) is not int or not 0 <= n <= 50 for n in pool_slots)):
            raise ValueError("invalid remaining pool capacities")
        request[0].append(pool_slots)
    if budget is not None:
        balance, prices = budget
        if (type(balance) is not int or not 0 <= balance <= spend_account.MAX_AMOUNT or len(prices) != len(rows)
                or any(len(row[2]) != len(line) or len(set(p for p, _ in row[2])) != len(line)
                       or any(type(x) is not int or not 1 <= x <= spend_account.MAX_AMOUNT for x in line)
                       for row, line in zip(rows, prices))):
            raise ValueError("invalid elastic price table")
        request.append([str(balance), [[str(x) for x in line] for line in prices]])
    try:
        result = subprocess.run([str(binary), "elastic-plan", "--stdin"],
                                input=json.dumps(request, separators=(",", ":")), capture_output=True,
                                text=True, timeout=2, check=True, env={"PATH": os.getenv("PATH", "")})
        pairs = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("elastic planner unavailable") from exc
    slots = max(0, available - policy["reserveMiB"]) // policy["workerMiB"]
    bound = min(limit, slots)
    if capacity is not None:
        ceiling, busy, contenders = capacity
        slots = min(max(0, ceiling - busy), slots)
        bound = min(bound, max(int(slots > 0), slots // contenders))
    if not isinstance(pairs, list) or len(pairs) > bound:
        raise ValueError("invalid elastic plan size")
    tasks, pools, counts = set(), {}, {}
    for pair in pairs:
        if (not isinstance(pair, list) or len(pair) != 2 or any(type(i) is not int for i in pair)):
            raise ValueError("invalid elastic plan shape")
        i, p = pair
        if (not 0 <= i < len(rows) or i in tasks
                or not any(k == p for k, _ in rows[i][2])):
            raise ValueError("invalid elastic assignment")
        if budget is not None:
            balance -= next(v for (key, _), v in zip(rows[i][2], prices[i]) if key == p)
            if balance < 0:
                raise ValueError("elastic plan exceeds available budget")
        seat = rows[i][0]
        counts[seat] = counts.get(seat, 0) + 1
        if counts[seat] > (capacities[seat] if capacities is not None else policy["perSeat"]):
            raise ValueError("elastic seat limit exceeded")
        tasks.add(i)
        pools[p] = pools.get(p, 0) + 1
        if pools[p] > (pool_slots[p] if pool_slots is not None else 1):
            raise ValueError("elastic pool capacity exceeded")
    return pairs


def pool_open(root, pool):
    try:
        until = json.loads((Path(root) / "resource-pools" / (pool + ".json")).read_text())["until"]
        return type(until) in (int, float) and 0 <= until <= time.time()
    except FileNotFoundError:
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def select(root, loaded, ready, limit, policy, allow_subscription, runtime, config, contenders=1, spend_scope=None, *, review_authors=None, allocate=None):
    stamp = resource_stamp(root)
    goal_root, goal, children = loaded
    group = hashlib.sha256(json.dumps([goal_root["id"], goal["digest"]]).encode()).hexdigest()
    _, registry, index, revision = config.snapshot(root, runtime)
    pool = registry["agentPool"]
    # A review consumes a separately priced model call, never an additional
    # construction dispatch. The host must still check independent identity.
    reviewing = review_authors is not None
    cap = min(limit, pool["maxConcurrent"])
    if not reviewing:
        cap = max(0, min(cap, goal["contract"]["maxDispatches"] - goal["dispatchCount"]))
    directory = Path(root) / "elastic-capacity"
    with runtime.lock(directory / "allocate.lock"):
        live = _active(directory, runtime)
        busy = occupied(root, runtime, live)
    ceiling = min(pool["maxConcurrent"], _ceiling(policy, live))
    # Already running goals have taken their share. Do not divide the
    # remaining slots by those same goals a second time.
    served = {r.get("group") for r in live if r.get("group") and r["group"] != group}
    contenders = max(1, contenders - len(served))
    memory = _headroom(live, policy, cap)
    if not cap:
        return [], "capacity_or_dispatch_limit"
    if busy >= ceiling:
        return [], "agent_capacity"
    if memory < policy["reserveMiB"] + policy["workerMiB"]:
        return [], "memory_pressure"
    if resource_stamp(root) != stamp:
        return [], "configuration_changed"
    required = {"text", "image"} if not reviewing and goal["contract"].get("images") else {"text"}
    ids = {t["id"]: i for i, t in enumerate(children)}
    seats, pools, routes, rows, usable = {}, {}, {}, [], {}
    allocations = {t["id"]: spend_account.stages.task_allocation(spend_scope, t, review=reviewing)
                   for t in children if t["id"] in ready and spend_scope}
    quote_book, error = spend_account.routing_snapshot(root, spend_scope, allocations)
    if error:
        return [], error
    prices = []
    quota = None
    blocked = None

    def choices(owner, effort, author, available, task):
        nonlocal quota, blocked
        import review_families
        routes = (registry["seats"][owner]["bindings"] if reviewing else
                  review_families.authors(goal, registry, index, owner, allow_subscription, task))
        bindings = [b for b in routes if b in pool["bindings"]]
        if reviewing:
            import goal_review
            permitted = goal_review.routes(registry, index, owner, author, allow_subscription=allow_subscription)
            slots = policy.get("poolSlots", {})
            bindings = [b for b in bindings if b in permitted
                        and slots.get(index[b["sourceId"]]["quotaPool"], 1) > 1]
        candidates = {}
        if not _seat_remaining(live, policy, owner):
            blocked = "seat_capacity"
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
                usable[name] = _pool_remaining(live, policy, name) if pool_open(root, name) else 0
                path = Path(root) / "resource-pools" / (name + ".json")
                if usable[name] and not pool_capacity.available(path, policy.get("poolSlots", {}).get(name, 1)):
                    usable[name] = 0
                    blocked = "pool_reserved"
            if not usable[name]:
                if any(r["pool"] == name for r in live):
                    blocked = "pool_reserved"
                continue
            if src.get("quotaProvider"):
                if quota is None:
                    quota = runtime.qe.read_json(Path(root) / "quota-live.json")
                if runtime.qe.route_evidence(quota, src["quotaProvider"], b["model"])["status"] != "quota_ok":
                    continue
            price = 0
            if quote_book is not None:
                price = quote_book.quote(b, src)
                if price is None or price > available:
                    blocked = "budget_unpriced" if price is None else "budget_exhausted"
                    continue
            p = pools.setdefault(name, len(pools))
            tier = int(src["funding"] != "free")
            if p not in candidates or (price, tier) < (candidates[p][2], candidates[p][0]):
                candidates[p] = (tier, b, price)
        return candidates

    keys = []
    for t in children:
        owner = "menxia.1" if reviewing else t["owner"]
        step = t["goalStep"]
        key = (owner, "max", review_authors.get(t["id"])) if reviewing else (owner, step["effort"], None)
        key += (quote_book.per_step.get(t["id"], quote_book.available) if quote_book else None,)
        # Equal construction headroom does not imply equal review headroom.
        cache_key = key + (step["key"],) if not reviewing and "delegationBinding" in goal else key
        keys.append(cache_key)
        if t["id"] in ready and cache_key not in routes:
            routes[cache_key] = choices(*key, t)
        key = cache_key
        edges = [[p, v[0]] for p, v in routes[key].items()] if t["id"] in ready else []
        if quote_book is not None:
            prices.append([routes[key][p][2] for p, _ in edges])
        rows.append([seats.setdefault(owner, len(seats)), [ids[d] for d in step["dependencyIds"]], edges])
    if not pools:
        return [], blocked or "no_eligible_pool"
    if allocate is not None:
        permitted = allocate({t["id"] for t, row in zip(children, rows) if row[2]})
        if not permitted:
            return [], "organization_waiting"
        for i, task in enumerate(children):
            if task["id"] not in permitted:
                rows[i][2] = []
                if quote_book is not None:
                    prices[i] = []
    remaining = [_seat_remaining(live, policy, owner) for owner in seats]
    # Group limits can remove every edge to the last pool. Keep the
    # original indices for surviving middle pools and their price rows.
    used = max((p for _, _, edges in rows for p, _ in edges), default=-1) + 1
    if not used:
        return [], "organization_waiting"
    slots = [usable[name] for name in pools][:used]
    pairs = solve(runtime.org._console_core_bin(), rows, cap, policy, memory, capacities=remaining,
                  pool_slots=slots if any(n > 1 for n in slots) else None,
                  capacity=(ceiling, busy, contenders),
                  budget=(quote_book.available, prices) if quote_book is not None else None)
    selected = []
    for i, p in pairs:
        t = children[i]
        binding = routes[keys[i]][p][1]
        name = index[binding["sourceId"]]["quotaPool"]
        route = Admission(name, ceiling, stamp, policy.get("poolSlots", {}).get(name, 1),
                          group, uuid.uuid4().hex, quote_book.revision if quote_book else 0)
        selected.append((t, revision, binding, route))
    return selected, None if selected else "no_assignment"


def _headroom(live, policy, requested=1):
    reserve = max([policy["reserveMiB"]] + [row["reserveMiB"] for row in live])
    held = sum(row["workerMiB"] for row in live)
    free = available_mib()
    if free < reserve + policy["workerMiB"]:
        return 0  # Includes PSI pauses. Already allocated memory is never free.
    if held and free - held < reserve + requested * policy["workerMiB"]:
        # Avoid smaps scans except near the limit. Re-sample after measurement
        # so a growing child cannot be credited against an older free count.
        held -= worker_memory.resident_mib(live)
        free = min(free, available_mib())
    return max(0, free - held - reserve + policy["reserveMiB"])


def _pool_remaining(live, policy, name):
    siblings = [r for r in live if r["pool"] == name]
    limit = min([policy.get("poolSlots", {}).get(name, 1)] + [r.get("width", 1) for r in siblings])
    return max(0, limit - len(siblings))


def _seat_remaining(live, policy, owner):
    siblings = [row for row in live if row["owner"] == owner]
    ceiling = min([policy["perSeat"]] + [row["perSeat"] for row in siblings])
    return max(0, ceiling - len(siblings))


@contextmanager
def reserve(root, runtime, owner, pool, policy, *, group=None):
    """Serialize admission, then drop the allocation lock before any model I/O."""
    directory = Path(root) / "elastic-capacity"
    admission = pool if isinstance(pool, Admission) else None
    if admission:
        pool = admission.pool

    @contextmanager
    def scan():
        with runtime.lock(directory / "allocate.lock"):
            live = _active(directory, runtime)
            yield live, occupied(root, runtime, live) if admission else 0

    def acquire(live, busy):
        if admission and resource_stamp(root) != admission.stamp:
            reason = "configuration_changed"
        elif len(live) >= _ceiling(policy, live):
            reason = "agent_capacity"
        elif admission and busy >= admission.ceiling:
            reason = "agent_capacity"
        elif pool is not None and not _pool_remaining(live, policy, pool):
            reason = "pool_reserved"
        elif not _seat_remaining(live, policy, owner):
            reason = "seat_capacity"
        elif _headroom(live, policy) < policy["reserveMiB"] + policy["workerMiB"]:
            reason = "memory_pressure"
        elif pool is not None and not pool_open(root, pool):
            reason = "pool_unavailable"
        else:
            reason = None
            ticket = admission.ticket if admission and admission.ticket else uuid.uuid4().hex
            if not re.fullmatch("[0-9a-f]{32}", ticket):
                raise ValueError("invalid lease identity")
            path = directory / (ticket + ".lease")
            # Do not expose a locked, partially written lease to another
            # allocator, even when the caller is waiting for a group reply.
            with ExitStack() as candidate:
                candidate.enter_context(runtime.lock(path, nonblocking=True))
                lease = {k: v for k, v in policy.items() if k != "poolSlots"}
                lease.update(owner=owner, pool=pool, group=admission.group if admission else "",
                             width=policy.get("poolSlots", {}).get(pool, 1))
                path.write_text(json.dumps(lease))
                worker_memory.open_ticket(ticket)
                candidate.callback(worker_memory.close_ticket, ticket)
                lease["_ticket"] = ticket
                live.append(lease)
                held.enter_context(candidate.pop_all())
        return reason

    with ExitStack() as held:
        if group is None or admission is None:
            with scan() as state:
                reason = acquire(*state)
        else:
            reason = group.admit(root, runtime, scan, acquire)
        yield reason


def validate_wakeup_limits(raw):
    if type(raw.get("maxConcurrent", 1)) is not int or not 1 <= raw.get("maxConcurrent", 1) <= 4:
        raise ValueError("maxConcurrent must be 1–4")
    if "elastic" in raw:
        validate(raw["elastic"])
    ceiling = raw["elastic"].get("maxWorkers", 20) if "elastic" in raw else 4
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
