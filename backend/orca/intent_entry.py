"""Private host adapter for fixed text contracts. Never deserialize a grant from model output."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import time

import decision_record
from intent_constraints import execution_conflict
from channel_tasks import ChannelTasks


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                                     separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Grant:
    subject: str
    project: str
    ledger: str
    channel: str
    contract_digest: str
    generation: int
    expires: int


def decide(db, channel, contract, *, subject, project, mode, generation, grant,
           preference=None, now=None, version="1", materials=None):
    """Caller owns identity, clock and live grant. A sealed result is never a bearer token."""
    now = int(time.time()) if now is None else now
    if type(generation) is not int or generation < 1 or type(now) is not int:
        raise ValueError("invalid version or clock")
    if not all(isinstance(x, str) and x.strip() for x in
               (subject, project, channel, contract["requestId"], contract["originalInput"])):
        raise ValueError("missing provenance")
    fingerprint = digest(contract)
    known = ("discuss", "suggest", "execute", "pause", "correct", "accept")
    reason = mode if mode in known else "unknown"
    if mode == "execute":
        reason = "missing_grant"
        if type(grant) is Grant:
            expected = Grant(subject, project, str(Path(db).resolve()), channel, fingerprint,
                             generation, grant.expires)
            if grant != expected or type(grant.generation) is not int:
                reason = "scope_changed"
            elif type(grant.expires) is not int or now >= min(grant.expires, contract["expiresAt"]):
                reason = "expired"
            elif grant.expires < contract["expiresAt"]:
                # The channel dispatcher enforces the exact contract deadline.
                # Never register a longer-lived authority than the host gave us.
                reason = "grant_too_short"
            else:
                reason = execution_conflict(contract["originalInput"]) or "authorized"
    allowed = reason == "authorized"
    refs = ()
    material_digest = None
    if materials is not None:
        memory, scope, required = materials
        if (scope.owner, scope.project, scope.generation, scope.purpose) != (
                subject, project, generation, "decision"):
            raise PermissionError("material scope mismatch")
        if scope.seat != "zhongshu.1":
            raise PermissionError("wrong decision seat")
        bundle = memory.compile(scope, required=required, now=now)
        refs = bundle.refs
        material_digest = digest([scope.partition, bundle.model_input])
    return decision_record.seal(
        db, subject=subject, project=project, request_id=contract["requestId"],
        version="intent:" + version, input_version=digest([channel, fingerprint, mode, refs, material_digest]),
        policy_version=str(generation), samples=refs, options=["discuss", "execute"],
        risks=[] if allowed else [reason], recommendation="execute" if allowed else "discuss",
        action_allowed=allowed, stop_reason=reason, reopen="new authorized revision", now=now)


def submit(db, channel, contract, **context):
    """Only explicit host execution may enter the existing validated goal ledger."""
    fixed = json.loads(json.dumps(contract, allow_nan=False))
    decision = decide(db, channel, fixed, **context)
    if not decision["action_allowed"]:
        return decision, None
    owner = digest([decision["subject"], decision["project"]])
    link = None
    if context.get("materials") is not None:
        import intent_materials
        link = intent_materials.bind(db, channel, fixed, decision, context["materials"])
    return decision, ChannelTasks(db).create_goal(channel, fixed, intent_owner=owner, intent_materials=link,
                                                  intent_generation=context["generation"])
