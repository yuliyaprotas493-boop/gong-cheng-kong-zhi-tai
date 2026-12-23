"""Read-only delegated repair proofs. The caller owns the live enrollment fence."""
import hashlib
import json
from pathlib import Path

import accepted_cost
from channel_tasks import ChannelTasks
from channels import goal_contract as gc
import goal_review
import review_families
import spend_intent
import step_history
import step_proof
import task_text


class _Prior:
    """Render the historical prompt with the ledger's own implementation."""

    def __init__(self, store, task):
        self.task = task
        self._lock = store._lock
        self._channel_ref = store._channel_ref
        self.get_task = store.get_task
        self._ref = store._task_ref
        self.path = store.path

    def _task_ref(self, tid):
        return self.task if tid == self.task["id"] else self._ref(tid)

    text_input = ChannelTasks.text_input


def _rejection(store, directory, task, output, families, proof):
    run = task["textExecution"]
    review = run["review"]
    evidence = review["modelEvidence"]
    marker = run["autoReview"]
    prior = _Prior(store, task)
    prompt = prior.text_input(task["id"])
    contract = store._task_ref(task["root"])["goalContract"]["contract"]
    step = task["goalStep"]
    subscription = gc.allows_subscription(contract)
    inputs = [task["owner"], step["action"], None, prompt, ["text"], step["effort"], subscription]
    fingerprint = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if (run["status"] != "review_rejected" or review["method"] != "model"
            or review["approved"] is not False or evidence["decision"] != "reject"
            or review["outputDigest"] != run["outputDigest"] or not review["evidence"].strip()
            or run["seat"] != task["owner"] or run["action"] != step["action"] or run["effort"] != step["effort"]
            or run["allowSubscription"] is not subscription or run["receiptFingerprint"] != fingerprint
            or type(run["repairRevision"]) is not int or type(marker["claimRevision"]) is not int
            or marker["claimRevision"] + 1 != run["repairRevision"]
            or type(run["claimRevision"]) is not int or run["claimRevision"] >= marker["claimRevision"]
            or run["inputDigest"] != hashlib.sha256(prompt.encode()).hexdigest()
            or not review_families.independent(families, evidence["authorModel"], evidence["actualModel"])):
        raise ValueError("unproven rejected attempt")
    # Use the unmodified store for the full dispatch inventory and the task
    # with just its earlier attempts for the original slot and stage allocation.
    actual = task_text.read_output(directory, task, store, proof)
    if output is not None and output != actual:
        raise ValueError("rejected output changed")
    goal_review.verify_model_review(prior, directory, task, actual, proof)
    for item, sealed in ((run, run["receiptDigest"]), (marker, evidence["receiptDigest"])):
        receipt = accepted_cost._receipt(directory, item["invocation"])
        if ("budget" not in receipt or gc.digest(receipt) != sealed
                or not proof.db.execute("SELECT 1 FROM charges WHERE invocation=? AND published=1",
                                        (item["invocation"],)).fetchone()):
            raise ValueError("unpublished repair evidence")


def verify(config, row, root, *, pending=None):
    """Verify rejected attempts and dependencies before repair, dispatch and signing."""
    try:
        rule = row["delegation"]
        limit = rule.get("repairLimit", 0)
        if type(limit) is not int or not 0 <= limit <= 3 or row["repairLimit"] != limit:
            return False
        db, directory = config["db"], Path(config["dataDir"]).resolve()
        goal = root["goalContract"]
        if not limit:
            if pending is not None:
                return False
            view = ChannelTasks.goal_view(db, root["id"])
            return not any(t.get("textAttemptHistory") for t in view.children_of(root["id"]))
        from delegated_goal import binding
        store = ChannelTasks.goal_view(db, root["id"])
        current = store.get_task(root["id"])
        if (current["goalContract"]["digest"] != row["approvedPlan"] or row["id"] != root["id"]
                or current["goalContract"]["delegationBinding"] != goal["delegationBinding"]
                or goal["delegationBinding"] != binding(rule, goal["delegationBinding"]["config"])
                or pending is not None and pending not in goal["stepIds"].values()):
            return False
        tasks = gc.active_plan_children(store, current)
        histories = [task.get("textAttemptHistory", []) for task in tasks]
        if not all(type(items) is list for items in histories) or sum(map(len, histories)) + int(pending is not None) > limit:
            return False
        # The same request-wide check covers in-flight claims, receipts and
        # charges even when both the task ledger and local slots roll back.
        step_history.require_plan(store, current["goalContract"], directory)
        families = {tuple(v[:3]): v[3] for v in rule["families"]}
        dependencies = {}
        with spend_intent.Evidence(directory) as proof:
            for task in tasks:
                history = task.get("textAttemptHistory", [])
                if not history and task["id"] != pending:
                    continue
                dependencies.update(step_proof.prerequisites(store, task))
                previous = 0
                for index, entry in enumerate(history):
                    if (not isinstance(entry["output"], str)
                            or entry["execution"]["claimRevision"] <= previous):
                        return False
                    prior = dict(task, textAttemptHistory=history[:index], textExecution=entry["execution"])
                    _rejection(store, directory, prior, entry["output"], families, proof)
                    previous = entry["execution"]["repairRevision"]
                active = task.get("textExecution")
                if active and (type(active["claimRevision"]) is not int or active["claimRevision"] <= previous
                               or active["inputDigest"] != hashlib.sha256(store.text_input(task["id"]).encode()).hexdigest()):
                    return False
                if task["id"] == pending:
                    if not gc.repair_due(task, limit):
                        return False
                    _rejection(store, directory, task, None, families, proof)
        if dependencies:
            step_proof.require(store, directory, dependencies.values())
            step_proof.delegated(config, row, current, dependencies)
        return True
    except accepted_cost._ERRORS:
        return False
