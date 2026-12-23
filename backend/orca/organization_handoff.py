"""B6 local, read-only handoff from a trusted ledger to one fresh session.

The source host owns the live grant, clock and ledger. A remote result has
no write path here. Existing task leases and receipts remain authoritative.
"""
from dataclasses import dataclass
from pathlib import Path
import secrets
import time

import goal_runner as runner
from channels import goal_contract as gc


@dataclass(frozen=True, repr=False)
class Endpoint:
    owner: str
    project: str
    ledger: str
    environment: str
    model: str

    def __post_init__(self):
        if not all(type(v) is str and v.strip() for v in vars(self).values()):
            raise ValueError("invalid handoff endpoint")
        if str(Path(self.ledger).resolve()) != self.ledger:
            raise ValueError("canonical ledger path required")


@dataclass(frozen=True, repr=False)
class Grant:
    source: Endpoint
    target: Endpoint
    goal_id: str
    step: str
    snapshot: str
    generation: int
    expires: int
    evidence: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if (type(self.source) is not Endpoint or type(self.target) is not Endpoint
                or any(type(v) is not str or not v.strip() for v in (self.goal_id, self.step, self.snapshot))
                or type(self.generation) is not int or self.generation < 1
                or type(self.expires) is not int or self.expires < 1
                or type(self.evidence) is not tuple or len(self.evidence) > 100
                or any(type(row) is not tuple or len(row) != 2
                       or any(type(v) is not str or not v for v in row) for row in self.evidence)
                or len(dict(self.evidence)) != len(self.evidence)):
            raise ValueError("invalid handoff grant")


def _check(grant, current, peer_time):
    # Read the current grant outside any restored private copy. Missing,
    # expired or disconnected authority must not revive an old capability.
    now = int(time.time())
    live = current()
    if (type(live) is not Grant or live != grant or type(peer_time) is not int
            or abs(now - peer_time) > 5 or max(now, peer_time) >= grant.expires):
        raise PermissionError("handoff authorization unavailable")


def open_session(db, *, source, target, grant, current, peer_time):
    """Return only the exact authorized task, criteria and accepted dependencies.

    current() is a trusted local lookup, never an endpoint-provided assertion.
    A grant binds the complete plan snapshot including task and review versions.
    """
    if (type(grant) is not Grant or type(source) is not Endpoint or type(target) is not Endpoint
            or grant.source != source or grant.target != target or str(Path(db).resolve()) != source.ledger):
        raise PermissionError("handoff scope mismatch")
    _check(grant, current, peer_time)
    with runner.mr.lock(runner.tt.task_lock(db, grant.goal_id)):
        store = runner.ChannelTasks(db)
        root, goal, tasks = runner.load_goal(store, grant.goal_id)
        contract = goal["contract"]
        if (gc.plan_snapshot(store, root) != grant.snapshot or grant.expires > contract["expiresAt"]
                or root["state"] not in ("queued", "waiting")):
            raise PermissionError("handoff plan changed")
        states = runner.snapshot_states(store, tasks)
        if any(s in ("ready_recover", "reconciliation_required", "ready_finalize") for s in states.values()):
            raise ValueError("recover existing evidence before handoff")
        by_key = {t["goalStep"]["key"]: t for t in tasks}
        task = by_key.get(grant.step)
        if (not task or states[task["id"]] != "ready"
                or task.get("manualRepairAwaitingDispatch", False) is not False):
            raise ValueError("handoff step unavailable")
        plan = next(s for s in contract["steps"] if s["key"] == grant.step)
        proofs = dict(grant.evidence)
        if set(proofs) != set(plan["dependsOn"]):
            raise PermissionError("dependency scope mismatch")
        evidence = []
        for key in plan["dependsOn"]:
            dependency = by_key[key]
            if (states[dependency["id"]] != "accepted"
                    or proofs[key] != dependency["textExecution"]["outputDigest"]):
                raise PermissionError("dependency not verified")
            evidence.append({"digest": proofs[key], "text": dependency["result"]})
        _check(grant, current, peer_time)
        return {"session": secrets.token_hex(16), "version": goal.get("planRevision", 1),
                "action": plan["action"], "instruction": plan["instruction"],
                "boundaries": contract["boundaries"], "acceptance": contract["acceptance"],
                "expires": grant.expires, "evidence": evidence}
