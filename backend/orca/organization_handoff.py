"""B6 local, read-only handoff from a trusted ledger to one fresh session.

The source host owns the live grant, clock and ledger. A remote result has
no write path here. Existing task leases and receipts remain authoritative.
"""
from contextlib import nullcontext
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
    enrollment_id: str | None = None

    def __post_init__(self):
        if (type(self.source) is not Endpoint or type(self.target) is not Endpoint
                or any(type(v) is not str or not v.strip() for v in (self.goal_id, self.step, self.snapshot))
                or type(self.generation) is not int or self.generation < 1
                or type(self.expires) is not int or self.expires < 1
                or self.enrollment_id is not None and (
                    type(self.enrollment_id) is not str or not self.enrollment_id.strip())
                or type(self.evidence) is not tuple or len(self.evidence) > 100
                or any(type(row) is not tuple or len(row) != 2
                       or any(type(v) is not str or not v for v in row) for row in self.evidence)
                or len(dict(self.evidence)) != len(self.evidence)):
            raise ValueError("invalid handoff grant")


def _check(grant, current, peer_time):
    # Read the current grant outside any restored private copy. Missing,
    # expired or disconnected authority must not revive an old capability.
    try:
        live = current()
    except OSError:
        raise PermissionError("handoff authorization unavailable") from None
    if type(live) is not Grant or live != grant:
        raise PermissionError("handoff authorization unavailable")
    _clock(grant, peer_time)


def _clock(grant, peer_time):
    now = int(time.time())
    if (type(peer_time) is not int or abs(now - peer_time) > 5
            or max(now, peer_time) >= grant.expires):
        raise PermissionError("handoff authorization unavailable")


def _access(db, root, grant):
    """A handoff grant may narrow, but never substitute for, the source grant."""
    goal = root["goalContract"]
    from channels import goal_origin
    if not goal_origin.recognized(db, goal):
        raise PermissionError("handoff origin requires review")
    if "intentOwner" not in goal and ("intentGeneration" in goal or "intentBinding" in goal):
        raise PermissionError("handoff source changed")
    if "intentOwner" in goal:
        from intent_entry import digest
        from channel_tasks_goal import fixed_binding
        generation = goal.get("intentGeneration")
        if (type(generation) is not int or generation != grant.generation
                or digest([grant.source.owner, grant.source.project]) != goal["intentOwner"]
                or goal.get("intentBinding") != fixed_binding(
                    db, root["channel_id"], gc.digest(goal["contract"]), goal["intentOwner"],
                    generation, goal.get("intentMaterials"))):
            raise PermissionError("handoff source changed")
    if "intentMaterials" in goal:
        from intent_materials import require_current
        require_current(db, goal)
    from organization_policy import require_handoff
    if "delegationBinding" not in goal:
        require_handoff(db, root, grant.step, grant.expires)
        if grant.enrollment_id is not None:
            raise PermissionError("handoff enrollment mismatch")
        return
    import delegated_goal
    import goal_wakeup
    try:
        bound = goal["delegationBinding"]
        config = goal_wakeup.read_config(bound["config"])
        row = next((r for r in config["goals"] if r["id"] == grant.goal_id), None)
        if (row and grant.enrollment_id and row.get("enrollmentId") == grant.enrollment_id
                and bound["subject"] == grant.source.owner and bound["project"] == grant.source.project
                and grant.generation == bound["generation"] and grant.expires <= row["delegation"]["expires"]
                and Path(config["db"]).resolve() == Path(db).resolve()
                and delegated_goal.live(config, row, root)):
            require_handoff(db, root, grant.step, grant.expires, row)
            return
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise PermissionError("handoff delegation unavailable")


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
        _access(db, root, grant)
        if any(((task.get("textExecution") or {}).get("autoReview") or {}).get("status")
               in ("claimed", "reconciliation_required") for task in tasks):
            raise ValueError("recover existing review evidence before handoff")
        states = runner.snapshot_states(store, tasks)
        if any(s in ("ready_recover", "reconciliation_required", "ready_finalize", "review_required")
               for s in states.values()):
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
        from channel_tasks import BlockedError
        from result_scope import require_scope
        try:
            require_scope(contract.get("contextFiles"), None, plan["instruction"],
                          contract["boundaries"], contract["acceptance"], evidence)
        except BlockedError:
            raise PermissionError("restricted source context in handoff") from None
        _check(grant, current, peer_time)
        # current() can block or observe an intervening revocation. Re-read
        # the source after it returns and fence enrollment writers at release.
        from task_snapshot import JsonSnapshot
        bound = goal.get("delegationBinding")
        lock = runner.mr.lock(JsonSnapshot(bound["config"]).lock_path) if bound else nullcontext()
        with lock:
            fresh = runner.ChannelTasks(db)
            latest = fresh.get_task(grant.goal_id)
            if gc.plan_snapshot(fresh, latest) != grant.snapshot:
                raise PermissionError("handoff plan changed")
            _access(db, latest, grant)
            from step_proof import dependencies
            from channel_tasks import ChannelTaskError
            location = Path(grant.source.environment)
            try:
                dependencies(db, location if location.is_absolute() else Path(db).resolve().parent,
                             fresh, fresh.get_task(task["id"]), handoff=True)
            except (ChannelTaskError, OSError, ValueError, KeyError, TypeError):
                raise PermissionError("unverified source evidence") from None
            _access(db, latest, grant)
            _clock(grant, peer_time)
            return {"session": secrets.token_hex(16), "version": goal.get("planRevision", 1),
                    "action": plan["action"], "instruction": plan["instruction"],
                    "boundaries": contract["boundaries"], "acceptance": contract["acceptance"],
                    "expires": grant.expires, "evidence": evidence}
