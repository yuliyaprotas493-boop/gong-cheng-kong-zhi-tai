"""Trusted local host only. No SSH endpoint, source write or automatic acceptance.

The host keeps one private control directory separate from both data roots.
grant.json there is the current serialized organization_handoff.Grant. Both
Endpoint.environment values are absolute data roots containing their ledgers.
Use 'scope' for the target account request (maxCalls=1), then 'describe' to
inspect the proposed permission. The target operator independently installs
the exact permit in <target>/handoff-permit.json (0600). 'run' consumes both.
Keep the control directory across restarts and grant changes.
"""
import argparse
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


def run(control, channel, seat):
    control = Path(control).resolve(strict=True)
    if control.stat().st_uid != os.getuid() or control.stat().st_mode & 0o077:
        raise PermissionError("private control directory required")
    grant = read_grant(control)
    for endpoint in (grant.source, grant.target):
        if control.is_relative_to(target.directory(endpoint)):
            raise PermissionError("separate host control directory required")
    invocation, scope = target.scope(grant)
    checkpoint = control / (invocation + ".json")
    root = target.directory(grant.target)
    receipt = root / "resource-receipts" / (invocation + ".json")
    permit_path = root / "handoff-permit.json"

    def packet():
        return handoff.open_session(grant.source.ledger, source=grant.source, target=grant.target,
                                    grant=grant, current=lambda: read_grant(control), peer_time=int(time.time()))

    with mr.lock(checkpoint.with_suffix(".lock")):
        permit, source, binding = target.describe(grant, channel, seat)
        if digest(target.private(permit_path)) != digest(permit):
            raise PermissionError("target authorization changed")
        job = packet()
        if job["action"] not in ("research", "document", "strategy") or not mr.org.permits(seat, job["action"]):
            raise PermissionError("text advice outside role")
        identity = digest([permit, {k: v for k, v in job.items() if k != "session"}])

        def authorized():
            current, _, _ = target.describe(grant, channel, seat)
            latest = packet()
            latest["session"] = job["session"]
            return latest == job and current == permit and digest(target.private(permit_path)) == digest(permit)

        def connect(selected, cwd):
            # run_bound rechecks before_prompt after the durable publication,
            # then verifies that the on-disk receipt still has its own hold.
            return target.client(permit, selected, cwd)

        record = None
        if checkpoint.exists():
            previous = target.private(checkpoint)
            if previous["identity"] != identity:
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
                job["session"] = previous["session"]
            else:
                return {"state": "reconciliation_required"}
        elif receipt.exists():
            return {"state": "reconciliation_required"}
        if record is None:
            # Durable before the first possible send. A crash, loss of the target
            # receipt or a changed target never causes an automatic resend.
            mr.atomic_json(checkpoint, {"identity": identity})
            prompt = json.dumps(dict(purpose="仅就指定步骤提供只读文本建议，等待人工复核。", task=job),
                                ensure_ascii=False, sort_keys=True)
            record = mr.run_bound(root, {source["id"]: source}, [binding], invocation, prompt,
                                  seat=seat, action=job["action"], effort="min",
                                  factory=connect,
                                  before_prompt=authorized, dispatch_generation=permit["generation"],
                                  spend_scope=scope)
            if not authorized():
                raise PermissionError("handoff revoked")
            if digest(target.private(receipt)) != digest(record):
                raise PermissionError("handoff receipt changed")
            if record["state"] == "resource_waiting" and target.unsent(root, permit, record, invocation, job["action"]):
                mr.atomic_json(checkpoint, dict(identity=identity, session=job["session"], waiting=digest(record)))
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
