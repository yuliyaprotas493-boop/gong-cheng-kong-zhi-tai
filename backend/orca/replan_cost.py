"""Include historical revision proposals in delegated spending proofs."""
import hashlib

import goal_planner
import task_text
from channels.goal_contract import digest


def include(store, root, task, calls, current, read_receipt):
    goal = task["goalContract"]
    # A delegation only covers its original plan, even if a later revision
    # happened to restore the same steps.
    version = goal.get("planRevision", 1)
    if type(version) is not int or version != 1:
        raise ValueError("delegated plan revised")
    for key, record in store._data.get("goalReplanning", {}).items():
        if record["goalId"] != task["id"]:
            if key == goal_planner.revision_key(task["id"], version):
                raise ValueError("revision belongs to another goal")
            continue
        name = record["invocation"]
        identity = (str(store.path.resolve()) + "\0" + key).encode()
        contract = goal["contract"]
        envelope = {k: v for k, v in contract.items() if k != "steps"}
        if (key != goal_planner.revision_key(task["id"], version)
                or name != "replan-" + hashlib.sha256(identity).hexdigest()
                or type(record["planRevision"]) is not int or record["planRevision"] != version
                or record["channelId"] != task["channel_id"]
                or record["scope"] != task_text.scope_of(root)
                or digest(record["envelope"]) != digest(envelope)
                or not record["replanContext"] or name in calls):
            raise ValueError("revision identity changed")
        receipt = read_receipt(root, name)
        if receipt["fingerprint"] != goal_planner.receipt_fingerprint(record):
            raise ValueError("revision prompt changed")
        calls[name] = ("replan", None, "muse.1", "strategy", digest(receipt))
        current.add(name)
