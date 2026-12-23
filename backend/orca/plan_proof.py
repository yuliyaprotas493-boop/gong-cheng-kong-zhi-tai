"""Publish a bound proposal's original receipt and the granted opinion slots together."""
import json

from channel_tasks import BlockedError, ChannelTasks
from channels.goal_contract import digest
import task_text


def read_record(store, request_id):
    records = store._data.get("goalPlanning", {})
    if not isinstance(records, dict) or request_id not in records:
        raise BlockedError("planning request not found")
    return records[request_id]


def current(store, record):
    channel = store.get_channel(record["channelId"])
    return channel["revision"] == record["channelRevision"] and channel["instructions"] == record["channelBrief"]


def existing_goal(store, request_id):
    return next((store.get_task(k) for k, t in store._data["tasks"].items() if (t.get("goalContract") or {}).get("contract", {}).get("requestId") == request_id), None)


def _digest(record, receipt):
    # An unchanged proposal text doesn't prove the generation, source, session,
    # or approved consultation limits. Pin the complete original response.
    return digest([{k: v for k, v in record.items() if k != "planningReceiptDigest"}, receipt])


def require(record, receipt):
    if "delegationBinding" in record and record.get("planningReceiptDigest") != _digest(record, receipt):
        raise BlockedError("original delegated planning receipt unavailable or changed")


def publish(db, root, record, receipt, generation, families):
    """A crash before publication leaves an unproven plan. Never reseal from disk on replay."""
    if "delegationBinding" not in record or receipt.get("state") != "completed":
        return record
    import goal_planner as planner
    import goal_review
    request = record["envelope"]["requestId"]
    if (receipt.get("dispatchGeneration") != generation or not generation
            or receipt.get("seat") != "muse.1" or receipt.get("action") != "strategy"
            or receipt.get("invocation") != record["invocation"]
            or receipt.get("fingerprint") != planner.receipt_fingerprint(record)):
        raise BlockedError("planning response identity changed")
    goal_review.actual_attempt(receipt)
    candidate = dict(record)
    if record.get("councils"):
        import council_budget
        patch = council_budget.after_plan(db, root, record, receipt, families)
        if patch not in ({}, {"councilSlots": {}}):
            raise BlockedError("consultation policy may only narrow the original grant")
        candidate.update(patch)
    candidate["planningReceiptDigest"] = _digest(candidate, receipt)
    with task_text.ledger_write(db):
        store = ChannelTasks(db)
        if (planner.read_record(store, request) != record or planner.existing_goal(store, request)
                or not planner.current(store, record)):
            raise BlockedError("original planning request changed")
        require(candidate, json.loads(planner.receipt_path(root, record).read_text()))
        store._data["goalPlanning"][request] = candidate
        store.save()
    return candidate
