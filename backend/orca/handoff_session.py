"""Trusted local host only. No SSH endpoint, task write or automatic acceptance.

The host keeps one private control directory separate from both data roots.
grant.json there is the current serialized organization_handoff.Grant. Both
Endpoint.environment values are absolute data roots containing their ledgers.
Use 'scope' for the target account request (maxCalls=1), then 'describe' to
inspect the proposed permission. The target operator independently installs
the exact permit in <target>/handoff-permit.json (0600). 'run' consumes both.
Keep the control directory across restarts and grant changes. Organizational
exchanges use separate approvals and a durable source claim via handoff_exchange.
"""
import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import time

import goal_review
import handoff_target as target
import model_resources as mr
import organization_handoff as handoff
from channels.goal_contract import digest


def read_grant(control):
    raw = target.private(control / "grant.json")
    for key in ("source", "target"):
        raw[key] = handoff.Endpoint(**raw[key])
    if not all(type(row) is list for row in raw.get("evidence", ())):
        raise ValueError("invalid dependency evidence")
    raw["evidence"] = tuple(tuple(row) for row in raw.get("evidence", ()))
    return handoff.Grant(**raw)


def run(control, channel, seat, *, exchange_action=None):
    """Only a new request may issue a call. All review operations are local reads."""
    exchange = exchange_action is not None
    if exchange and exchange_action not in ("offer", "permit", "request", "status", "target-review",
                                              "release", "source-review", "accept"):
        raise ValueError("unknown exchange action")
    control = Path(control).resolve(strict=True)
    if control.stat().st_uid != os.getuid() or control.stat().st_mode & 0o077:
        raise PermissionError("private control directory required")
    grant = read_grant(control)
    for endpoint in (grant.source, grant.target):
        directory = target.directory(endpoint)
        if control.is_relative_to(directory) or directory.is_relative_to(control):
            raise PermissionError("separate host control directory required")
    invocation, scope = target.scope(grant)
    checkpoint = control / (invocation + ".json")
    root = target.directory(grant.target)
    receipt = root / "resource-receipts" / (invocation + ".json")
    permit_path = root / "handoff-permit.json"
    origin = target.directory(grant.source)
    owner_claim = origin / (invocation + ".claim.json")
    if exchange and (origin.stat().st_uid != os.getuid() or origin.stat().st_mode & 0o077):
        raise PermissionError("private source environment required")

    def local_permit(permit):
        # An organizational exchange cannot be read through the single-owner
        # advisory command. Its approval and checkpoint identities are distinct.
        marks = (owner_claim, origin / (invocation + ".offer.json"), root / (invocation + ".permit.json"),
                 origin / "handoff-identity.json", root / "handoff-identity.json")
        if any(map(os.path.lexists, marks)) or digest(target.private(permit_path)) != digest(permit):
            raise PermissionError("target authorization changed")

    def packet():
        return handoff.open_session(grant.source.ledger, source=grant.source, target=grant.target,
                                    grant=grant, current=lambda: read_grant(control), peer_time=int(time.time()))

    owner_lock = mr.lock(owner_claim.with_suffix(".lock")) if exchange else nullcontext()
    with owner_lock, mr.lock(checkpoint.with_suffix(".lock")):
        permit, source, binding = target.describe(grant, channel, seat)
        if not exchange:
            local_permit(permit)
        job = packet()
        if job["action"] not in ("research", "document", "strategy") or not mr.org.permits(seat, job["action"]):
            raise PermissionError("text advice outside role")
        if exchange:
            from handoff_approval import Exchange
            approval = Exchange(control, grant, permit, job)
            if exchange_action in ("offer", "permit"):
                approval.preview(exchange_action)
                refreshed = packet()
                refreshed["session"] = job["session"]
                if refreshed != job or target.describe(grant, channel, seat)[0] != permit:
                    raise PermissionError("exchange preview changed")
                return approval.preview(exchange_action)
            approval.require()
            identity = approval.identity
        else:
            identity = digest([permit, {k: v for k, v in job.items() if k != "session"}])

        def authorized():
            current, _, _ = target.describe(grant, channel, seat)
            latest = packet()
            latest["session"] = job["session"]
            if exchange:
                approval.require()
                if target.private(owner_claim) != {"identity": identity}:
                    raise PermissionError("source claim changed")
            else:
                local_permit(permit)
            return latest == job and current == permit

        def connect(selected, cwd):
            # run_bound rechecks before_prompt after the durable publication,
            # then verifies that the on-disk receipt still has its own hold.
            return target.client(permit, selected, cwd)

        record = None
        waiting_digest = None
        if os.path.lexists(checkpoint):
            previous = target.private(checkpoint)
            preflight = "waiting" in previous and "receipt" not in previous
            if exchange:
                claim = {"identity": previous["identity"]}
                if preflight:
                    claim["preflight"] = digest(previous)
                if target.private(owner_claim) != claim:
                    raise PermissionError("source claim changed")
            if previous["identity"] != identity and not (exchange and preflight and approval.renewed(previous)):
                raise PermissionError("handoff authority changed")
            if not receipt.is_file():
                return {"state": "reconciliation_required"}
            saved = target.private(receipt)
            if previous.get("receipt"):
                if digest(saved) != previous["receipt"]:
                    raise PermissionError("handoff receipt changed")
                record = saved
            elif (previous.get("waiting") == digest(saved)
                  and target.unsent(root, permit, saved, invocation, job["action"])):
                if exchange:
                    approval.require_unpublished()
                    if exchange_action != "request":
                        return {"state": "resource_waiting"}
                    approval.require()
                    mr.atomic_json(owner_claim, {"identity": identity})
                waiting_digest = previous["waiting"]
                job["session"] = previous["session"]
            else:
                return {"state": "reconciliation_required"}
        elif os.path.lexists(receipt) or exchange and os.path.lexists(owner_claim):
            return {"state": "reconciliation_required"}
        elif exchange:
            approval.require_unpublished()
            if exchange_action == "status":
                return {"state": "not_requested"}
            if exchange_action != "request":
                raise PermissionError("no previous exchange")
            # This independent source record also fences a changed target or
            # a replacement control directory, even after loss of a checkpoint.
            mr.atomic_json(owner_claim, {"identity": identity})
        if record is None:
            # Durable before the first possible send. A crash, loss of the target
            # receipt or a changed target never causes an automatic resend.
            mr.atomic_json(checkpoint, {"identity": identity})
            prompt = json.dumps(dict(purpose="仅就指定步骤提供只读文本建议，等待人工复核。", task=job),
                                ensure_ascii=False, sort_keys=True)
            record = mr.run_bound(root, {source["id"]: source}, [binding], invocation, prompt,
                                  seat=seat, action=job["action"], effort="min",
                                  factory=connect, require_receipt=waiting_digest is not None,
                                  prior_guard=lambda prior: digest(prior) == waiting_digest,
                                  before_prompt=authorized, dispatch_generation=permit["generation"],
                                  spend_scope=scope)
            if not authorized():
                raise PermissionError("handoff revoked")
            if record["state"] in ("missing_receipt", "receipt_changed"):
                return {"state": "reconciliation_required"}
            if digest(target.private(receipt)) != digest(record):
                raise PermissionError("handoff receipt changed")
            if record["state"] == "resource_waiting" and target.unsent(root, permit, record, invocation, job["action"]):
                waiting = dict(identity=identity, session=job["session"], waiting=digest(record))
                if exchange:
                    budget = target.account.status(root)
                    if budget["revision"] != permit["revision"] or budget.get("reconciliationRequired"):
                        raise PermissionError("handoff budget changed")
                    waiting.update(accountCap=budget["capMicros"], revision=budget["revision"])
                    mr.atomic_json(owner_claim, dict(identity=identity, preflight=digest(waiting)))
                mr.atomic_json(checkpoint, waiting)
                return {"state": "resource_waiting"}
            if record["state"] != "completed":
                return {"state": "reconciliation_required"}
            mr.atomic_json(checkpoint, {"identity": identity, "receipt": digest(record)})
        actual = goal_review.actual_attempt(record)
        if (record["invocation"] != invocation or record["dispatchGeneration"] != permit["generation"]
                or record["seat"] != seat or record["action"] != job["action"]
                or actual["model"] != grant.target.model or actual["sourceId"] != permit["sourceId"]
                or record["budget"] != dict(revision=permit["revision"], unit=permit["unit"],
                                            reservedMicros=permit["reserveMicros"])
                or not authorized()):
            raise PermissionError("invalid advisory receipt")
        if not target.funded(root, permit, record):
            return {"state": "reconciliation_required"}
        if exchange:
            def validate():
                if (not authorized() or digest(target.private(receipt)) != digest(record)
                        or target.private(checkpoint) != {"identity": identity, "receipt": digest(record)}
                        or not target.funded(root, permit, record)):
                    raise PermissionError("exchange changed during review")

            return approval.finish(exchange_action, record, validate)
        return {"state": "review_required", "advice": record["output"], "receipt": digest(record)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("scope", "describe", "run"))
    parser.add_argument("control", type=Path)
    parser.add_argument("--channel")
    parser.add_argument("--seat")
    args = parser.parse_args(argv)
    if os.environ.get("SSH_ORIGINAL_COMMAND") is not None:
        raise PermissionError("local host only")
    if args.action == "scope":
        return {"scope": target.scope(read_grant(args.control))[1]}
    if not args.channel or not args.seat:
        parser.error("--channel and --seat required")
    if args.action == "describe":
        return target.describe(read_grant(args.control), args.channel, args.seat)[0]
    return run(args.control, args.channel, args.seat)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except Exception:
        print('{"error":"handoff_not_confirmed"}', file=sys.stderr)
        sys.exit(1)
