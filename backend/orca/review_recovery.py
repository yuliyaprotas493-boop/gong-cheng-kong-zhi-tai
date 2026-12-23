"""Adopt already claimed review evidence without a second provider call."""
from contextlib import ExitStack
import json

from channel_tasks import BlockedError, ChannelTaskError
from channels import goal_contract as gc
import model_resources as mr
from receipt_recovery import retry_safe
import review_execution as execution
import task_text as tt


def _read(root, marker):
    key = marker.get("invocation")
    if not mr.identifier(key):
        return {}
    path = root / "resource-receipts" / (key + ".json")
    with mr.lock(path.with_suffix(".lock")):
        try:
            record = json.loads(path.read_text())
        except (ValueError, OSError, RecursionError):
            return {}
    if not isinstance(record, dict) or record.get("invocation") != key:
        return {}
    return record


def _operation(wave, task):
    """Read outside the ledger lock, then validate again under the real CAS."""
    key = task["id"]
    marker = task["textExecution"]["autoReview"]
    identity = gc.digest(task)
    receipt = _read(wave.root, marker)

    def accept(store, valid):
        if gc.digest(store._task_ref(key)) != identity:
            raise BlockedError("review claim changed")
        claim = execution.prepare(store, valid, db=wave.db, root=wave.root, task_id=key,
            expected=task["revision"], plan=wave.resources, wave=wave, allocation=None, recovering=True)
        if not isinstance(claim, execution.Claim):
            return claim, None
        rec = receipt
        if rec.get("state") == "resource_waiting":
            # Only a verified, unsent attempt can return to a retryable state.
            if (rec.get("fingerprint") != execution.fingerprint(
                    marker, claim.author, claim.prompt, claim.subscription)
                    or not retry_safe(rec, marker["invocation"], marker["reviewer"])):
                rec = {}
        result, actual = execution.finish(store, valid, root=wave.root, task_id=key, claim=claim, rec=rec)
        return {**result, "attempted": False, "recovered": True}, actual
    return key, accept


def recover(wave, tasks):
    actions = []
    try:
        with ExitStack() as locks:
            for key in sorted(t["id"] for t in tasks):
                locks.enter_context(mr.lock(tt.task_lock(wave.db, key)))
            results = wave.finalize([_operation(wave, task) for task in tasks])
    except (ChannelTaskError, ValueError, OSError, KeyError, TypeError):
        results = [None] * len(tasks)
    registry, index = wave.resources[:2]
    for task, result in zip(tasks, results):
        if result is None:
            row = {"state": "requires_recheck", "attempted": False}
        else:
            row, actual = result
            if actual:
                execution.record_duty(wave.root, registry, index, task["textExecution"]["autoReview"],
                                      actual, row["decision"])
        actions.append({"taskId": task["id"], "action": "auto_review", **row})
    return actions
