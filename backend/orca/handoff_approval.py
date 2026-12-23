"""Independent local approvals. The host serializes each source invocation.

The caller checks the live grant and opens the authorized session, then checks
the original receipt, its funding and the task before calling finish.
"""
from dataclasses import asdict
import os
from pathlib import Path
import stat
import time

import handoff_target as target
import intent_entry
import model_resources as mr
from channel_tasks import ChannelTaskError, ChannelTasks
from channels.goal_contract import digest


def _read(path):
    try:
        if stat.S_IMODE(path.lstat().st_mode) == 0o600:
            value = target.private(path)
            if isinstance(value, dict):
                digest(value)  # Reject non-finite or malformed Unicode fields.
                return value
    except (OSError, ValueError, RecursionError):
        pass
    raise PermissionError("private approval unavailable")


def _endpoint(endpoint):
    path = target.directory(endpoint)
    raw = _read(path / "handoff-identity.json")
    epoch = raw.get("epoch")
    expected = dict(version=1, owner=endpoint.owner, project=endpoint.project,
                    ledger=endpoint.ledger, epoch=epoch)
    if type(epoch) is not int or epoch < 1 or digest(raw) != digest(expected):
        raise PermissionError("local identity mismatch")
    return raw


def _roots(control, grant):
    roots = (control, Path(grant.source.environment), Path(grant.target.environment))
    for index, root in enumerate(roots):
        info = root.stat()
        if (not stat.S_ISDIR(info.st_mode) or root.resolve(strict=True) != root
                or info.st_uid != os.getuid() or info.st_mode & 0o077
                or any(root.is_relative_to(other) or root.samefile(other)
                       for i, other in enumerate(roots) if i != index)):
            raise PermissionError("separate private roots required")
    if grant.source.owner == grant.target.owner:
        raise PermissionError("independent owners required")
    return _endpoint(grant.source), _endpoint(grant.target)


class Exchange:
    def __init__(self, control: Path, grant, permit: dict, job: dict):
        self.control, self.grant = control, grant
        self.source, self.target = Path(grant.source.environment), Path(grant.target.environment)
        self.invocation, _ = target.scope(grant)
        self.permit, self.job = permit, job
        self.identity = self._identity()

    def _identity(self):
        grant = self.grant
        try:
            endpoints = _roots(self.control, grant)
            goal = ChannelTasks(grant.source.ledger).get_task(grant.goal_id)["goalContract"]
            # open_session authenticates these bindings. Manual tasks can also
            # open sessions, but have no organizational authority to exchange.
            source = grant.source
            bound = goal.get("delegationBinding")
            if grant.enrollment_id:
                valid = ("intentOwner" not in goal and isinstance(bound, dict)
                         and goal.get("originKind", "delegated") == "delegated"
                         and bound.get("subject") == source.owner and bound.get("project") == source.project
                         and type(bound.get("generation")) is int and bound["generation"] == grant.generation)
            else:
                bound = goal.get("intentBinding")
                valid = ("delegationBinding" not in goal and goal.get("originKind") == "fixed"
                         and goal.get("intentOwner") == intent_entry.digest([source.owner, source.project])
                         and type(goal.get("intentGeneration")) is int
                         and goal["intentGeneration"] == grant.generation and bound)
            if not valid or time.time() >= grant.expires:
                raise PermissionError("bound source authorization required")
            work = {key: value for key, value in self.job.items() if key != "session"}
            return digest(["local-exchange-v1", str(self.control), endpoints, asdict(grant),
                           bound, self.permit, work])
        except (ChannelTaskError, OSError, ValueError, KeyError, TypeError, RuntimeError):
            raise PermissionError("exchange identity unavailable") from None

    def _path(self, action):
        root = self.source if action in ("offer", "accept", "accepted") else self.target
        return root / f"{self.invocation}.{action}.json"

    def _approval(self, action, receipt=None):
        value = dict(version=1, action=action, identity=self.identity)
        if receipt is not None:
            value["receipt"] = receipt
        return value

    def _check(self, action, receipt=None):
        if digest(_read(self._path(action))) != digest(self._approval(action, receipt)):
            raise PermissionError("approval changed")

    def _template(self, action, receipt=None):
        def party(endpoint):
            return dict(owner=endpoint.owner, project=endpoint.project, model=endpoint.model)

        summary = dict(source=party(self.grant.source), target=party(self.grant.target),
                       step=self.grant.step, expires=self.grant.expires, maxCalls=1,
                       dependencies=len(self.job["evidence"]),
                       **{k: self.job[k] for k in ("action", "instruction", "boundaries", "acceptance")},
                       **{k: self.permit[k] for k in ("seat", "channel", "unit", "capMicros", "reserveMicros")})
        return dict(approval=self._approval(action, receipt), file=self._path(action).name, summary=summary)

    def preview(self, action):
        if action not in ("offer", "permit") or self.identity != self._identity():
            raise PermissionError("invalid approval preview")
        if action == "permit":
            self._check("offer")
        return self._template(action)

    def require(self):
        if self.identity != self._identity():
            raise PermissionError("exchange authority changed")
        self._check("offer")
        self._check("permit")

    def _confirmed(self, decision, marker, receipt, commit):
        path = self._path(marker)
        try:
            path.lstat()
        except FileNotFoundError:
            if not commit:
                return False
            self._check(decision, receipt)
            mr.atomic_json(path, self._approval(marker, receipt))
        self._check(marker, receipt)
        self._check(decision, receipt)
        return True

    def finish(self, action, record):
        self.require()
        if (action not in ("request", "status", "target-review", "release", "source-review", "accept")
                or record.get("state") != "completed" or record.get("invocation") != self.invocation
                or not isinstance(record.get("output"), str) or not record["output"].strip()):
            raise PermissionError("invalid advisory result")
        receipt = digest(record)
        if os.path.lexists(self._path("accepted")) and not os.path.lexists(self._path("released")):
            raise PermissionError("missing release record")
        released = self._confirmed("release", "released", receipt, action == "release")
        if not released and action in ("source-review", "accept"):
            raise PermissionError("target release required")
        accepted = released and self._confirmed("accept", "accepted", receipt, action == "accept")
        if action in ("target-review", "source-review"):
            decision = "release" if action == "target-review" else "accept"
            return dict(self._template(decision, receipt), advice=record["output"], receipt=receipt)
        state = ("advice_accepted" if accepted else
                 "source_review_required" if released else "target_review_required")
        return dict(state=state, receipt=receipt)
