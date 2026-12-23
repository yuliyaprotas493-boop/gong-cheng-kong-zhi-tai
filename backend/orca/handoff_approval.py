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
from durable_files import sync_directory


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

    def _identity(self, revision=None):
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
                           bound, self.permit if revision is None else dict(self.permit, revision=revision), work])
        except (ChannelTaskError, OSError, ValueError, KeyError, TypeError, RuntimeError):
            raise PermissionError("exchange identity unavailable") from None

    def renewed(self, previous):
        # Recreate the original authorization by changing only the price revision.
        # Everything else, including account, route, task, grant and owners, is fixed.
        revision = previous.get("revision")
        cap = previous.get("accountCap")
        current = target.account.status(self.target)
        return (type(revision) is int and type(cap) is int
                and revision < current["revision"] == self.permit["revision"]
                and cap < current["capMicros"] and not current.get("reconciliationRequired")
                and previous["identity"] == self._identity(revision))

    def require_unpublished(self):
        for marker in ("released", "accepted"):
            path = self._path(marker)
            if any(os.path.lexists(path.with_suffix(ext)) for ext in (".json", ".pending.json", ".confirmed.json")):
                raise PermissionError("existing exchange requires reconciliation")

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

    def _phase(self, decision, marker, receipt):
        path = self._path(marker)
        seal = path.with_suffix(".confirmed.json")
        if not os.path.lexists(path):
            if os.path.lexists(seal) or os.path.lexists(path.with_suffix(".pending.json")):
                raise PermissionError("missing release record")
            return "missing"
        self._check(marker, receipt)
        self._check(decision, receipt)
        if not os.path.lexists(seal):
            return "pending"
        if digest(_read(seal)) != digest(self._approval(marker + "-confirmed", receipt)):
            raise PermissionError("confirmation changed")
        return "confirmed"

    def _phases(self, receipt):
        self.require()
        release = self._phase("release", "released", receipt)
        accept = self._phase("accept", "accepted", receipt)
        if ((release == "missing" and accept != "missing")
                or (release != "confirmed" and accept == "confirmed")):
            raise PermissionError("missing release record")
        return release, accept

    def finish(self, action, record, validate=None):
        if (action not in ("request", "status", "target-review", "release", "source-review", "accept")
                or record.get("state") != "completed" or record.get("invocation") != self.invocation
                or not isinstance(record.get("output"), str) or not record["output"].strip()):
            raise PermissionError("invalid advisory result")
        receipt = digest(record)
        release, accept = self._phases(receipt)
        if release != "confirmed" and action in ("source-review", "accept"):
            raise PermissionError("target release required")
        marker = {"release": "released", "accept": "accepted"}.get(action)
        commit = marker and (release if action == "release" else accept) != "confirmed"
        if commit:
            self._check(action, receipt)
            path = self._path(marker)
            if not os.path.lexists(path):
                mr.atomic_json(path, self._approval(marker, receipt))
            # An interruption leaves only a proposal. Even an exact restoration
            # of the originals cannot promote it without the explicit command.
            pending = path.with_suffix(".pending.json")
            seal = self._approval(marker + "-confirmed", receipt)
            if not os.path.lexists(pending):
                mr.atomic_json(pending, seal)
            if action == "release":
                release = "pending"
            else:
                accept = "pending"
        if validate:
            validate()
        if self._phases(receipt) != (release, accept):
            raise PermissionError("approval changed during review")
        if commit:
            if digest(_read(pending)) != digest(seal):
                raise PermissionError("pending confirmation changed")
            pending.rename(path.with_suffix(".confirmed.json"))
            sync_directory(path.parent)
            if action == "release":
                release = "confirmed"
            else:
                accept = "confirmed"
        if action in ("target-review", "source-review"):
            decision = "release" if action == "target-review" else "accept"
            return dict(self._template(decision, receipt), advice=record["output"], receipt=receipt)
        state = ("target_review_required" if release == "missing" else
                 "release_pending" if release == "pending" else
                 "source_review_required" if accept == "missing" else
                 "accept_pending" if accept == "pending" else "advice_accepted")
        return dict(state=state, receipt=receipt)
