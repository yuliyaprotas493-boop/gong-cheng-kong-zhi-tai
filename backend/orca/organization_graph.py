"""Trusted host grouping for the existing text goal contract.

Groups narrow a fixed proposal. They confer no execution or file access.
A wave is a scheduling hint only: dispatch still owns leases and live limits.
"""
from collections import Counter
from dataclasses import dataclass
import json
import math
from pathlib import PurePosixPath

import goal_runner as runner
from channels import goal_contract as gc


@dataclass(frozen=True)
class Group:
    key: str
    steps: tuple[str, ...]
    capabilities: tuple[str, ...]
    deadline: float
    width: int
    parent: str | None = None
    reads: tuple[str, ...] = ()
    writes: tuple[str, ...] = ()
    phase: str = "construction"
    accepted_by: str = "user"
    release: str = "terminal_or_expired"


def _time(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid graph clock")
    return value


def _check(group, contract, now):
    for label in (group.key, group.phase, group.accepted_by):
        if not isinstance(label, str) or not label.strip():
            raise ValueError("invalid organization label")
    if (not gc.KEY.fullmatch(group.key) or group.release != "terminal_or_expired"
            or (group.parent is not None and type(group.parent) is not str)
            or type(group.width) is not int or not 1 <= group.width <= 50
            or not now < _time(group.deadline) <= contract["expiresAt"]):
        raise ValueError("invalid group policy")
    for values in (group.steps, group.capabilities, group.reads, group.writes):
        if (type(values) is not tuple or len(values) > 100
                or any(type(v) is not str or not v.strip() for v in values)
                or len(set(values)) != len(values)):
            raise ValueError("invalid group constraints")
    for value in group.reads + group.writes:
        path = PurePosixPath(value)
        if (path.is_absolute() or not path.parts or ".." in path.parts
                or str(path) != value or "\\" in value or "\x00" in value):
            raise ValueError("expected canonical workspace resource")


def _lineage(group, index):
    chain = [group]
    while group.parent is not None:
        parent = index.get(group.parent)
        if parent is None or parent in chain:
            raise ValueError("missing or cyclic parent group")
        if (group.deadline > parent.deadline or group.width > parent.width
                or not set(group.capabilities) <= set(parent.capabilities)
                or not set(group.reads) <= set(parent.reads)
                or not set(group.writes) <= set(parent.writes)):
            raise ValueError("child exceeds parent authority")
        chain.append(parent)
        group = parent
    return tuple(chain)


@dataclass(frozen=True, repr=False)
class Graph:
    _proposal: str
    groups: tuple[Group, ...]

    @property
    def contract(self):
        return json.loads(self._proposal)

    def _paths(self):
        index = {g.key: g for g in self.groups}
        return {key: _lineage(g, index) for g in self.groups for key in g.steps}

    def ready(self, states, *, now, active=(), limit=20, admit=None, settled=()):
        """Filter a trusted readiness snapshot, counting in-flight claims first."""
        _time(now)
        paths = self._paths()
        if (set(states) != set(paths) or not set(active) <= set(paths)
                or type(limit) is not int or not 0 <= limit <= 50):
            raise ValueError("invalid organization snapshot")
        held = set(active)
        settled = set(settled)
        if not settled <= held:
            raise ValueError("unknown settled claim")
        counts, reads, writes = Counter(), set(), set()

        def occupy(chain, running=True):
            if running:
                counts.update(g.key for g in chain)
            reads.update(chain[0].reads)
            writes.update(chain[0].writes)

        for key in held:
            occupy(paths[key], key not in settled)
        chosen = []
        for step in self.contract["steps"]:
            if len(chosen) + len(held) - len(settled) >= limit:
                break
            key = step["key"]
            if key in held or states[key] != "ready":
                continue
            if any(states[k] != "accepted" or k in held for k in step["dependsOn"]):
                continue
            chain = paths[key]
            if any(now >= g.deadline or counts[g.key] >= g.width for g in chain):
                continue
            group = chain[0]
            if (writes.intersection(group.reads + group.writes) or reads.intersection(group.writes)):
                continue
            if admit is not None and not admit(key, group):
                continue
            occupy(chain)
            chosen.append(key)
        return tuple(chosen)

    def select(self, store, goal_id, *, now, limit=20):
        root, goal, tasks = runner.load_goal(store, goal_id)
        if goal["contract"] != self.contract:
            raise ValueError("stale organization graph")
        if root["state"] not in ("queued", "waiting"):
            return ()
        states = runner.snapshot_states(store, tasks)
        keyed = {t["goalStep"]["key"]: states[t["id"]] for t in tasks}
        active = {t["goalStep"]["key"] for t in tasks if t["state"] == "running"}
        available = self.contract["maxDispatches"] - goal["dispatchCount"]
        return self.ready(keyed, now=now, active=active, limit=min(limit, max(0, available) + len(active)))


def compile_graph(contract, groups=None, *, now, previous=None, locked=()):
    """Validate a private overlay. Keep exactly the proposal's steps and dependencies."""
    _time(now)
    gc.validate(contract, runner.mr.org.permits)
    steps = {step["key"]: step for step in contract["steps"]}
    actions = {s["action"] for s in steps.values()}
    if groups is None:
        groups = (Group("root", tuple(steps), tuple(sorted(actions)), contract["expiresAt"],
                        min(20, len(steps))),)
    if type(groups) not in (list, tuple) or not 1 <= len(groups) <= 100:
        raise ValueError("invalid group count")
    groups = tuple(groups)
    declared = []
    for group in groups:
        _check(group, contract, now)
        if not set(group.capabilities) <= actions:
            raise ValueError("capability outside proposal")
        declared.extend(group.steps)
    if (len({g.key for g in groups}) != len(groups) or len(declared) != len(steps)
            or set(declared) != set(steps) or sum(g.parent is None for g in groups) != 1):
        raise ValueError("expected one tree and exactly one group per step")
    graph = Graph(json.dumps(contract, allow_nan=False), groups)
    paths = graph._paths()
    if {g.key for chain in paths.values() for g in chain} != {g.key for g in groups}:
        raise ValueError("unused or disconnected group")
    for key, chain in paths.items():
        if steps[key]["action"] not in chain[0].capabilities:
            raise ValueError("step outside group capability")
    if previous is not None:
        prior = previous.contract
        old = {s["key"]: s for s in prior.pop("steps")}
        if prior != {k: v for k, v in contract.items() if k != "steps"}:
            raise ValueError("goal authorization changed")
        ancestry = previous._paths()
        for key in locked:
            if key not in old or old[key] != steps.get(key) or ancestry[key] != paths[key]:
                raise ValueError("locked step changed")
    elif locked:
        raise ValueError("locked steps require previous graph")
    return graph


def automatic(contract, width):
    """One lane pool per distinct phase and capability, no invented steps or edges."""
    from spend_stages import step_phase
    partitions = {}
    for step in contract["steps"]:
        partitions.setdefault((step_phase(step["key"]), step["action"]), []).append(step["key"])
    deadline = contract["expiresAt"]
    width = min(width, len(contract["steps"]))
    parent = "root" if len(partitions) > 1 else None
    groups = [Group(f"group_{i}", tuple(keys), (action,), deadline, min(width, len(keys)),
                    parent, phase=phase)
              for i, ((phase, action), keys) in enumerate(partitions.items())]
    if parent:
        groups.insert(0, Group(parent, (), tuple(sorted({a for _, a in partitions})), deadline, width))
    # The contract may already have expired during receipt recovery. ready()
    # checks live deadlines and suppresses new work without blocking recovery.
    return compile_graph(contract, groups, now=0)


def tick(db, data_dir, goal_id, *, groups=None, factory, **options):
    """Single offline host entry. Compile against the actual active plan."""
    store = runner.ChannelTasks.goal_view(db, goal_id)
    _, goal, _ = runner.load_goal(store, goal_id)
    # Re-open a partially expired tree. ready() checks every live deadline.
    graph = compile_graph(goal["contract"], groups, now=0)
    return runner.tick(db, data_dir, goal_id, graph=graph, factory=factory, **options)
