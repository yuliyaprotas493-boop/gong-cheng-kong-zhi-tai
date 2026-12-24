"""Aggregate only the opinion steps bound to the enrolled delegated plan."""
import hashlib
import json
from pathlib import Path
import sqlite3

import accepted_cost
import decision_rooms
import goal_review
import goal_runner
import goal_wakeup
import receipt_recovery
import spend_intent
import step_history
import step_proof
import task_text
from channel_tasks import ChannelTaskError, ChannelTasks
from channels import goal_contract as gc
from delegated_goal import live


_ERRORS = (ChannelTaskError, ValueError, OSError, KeyError, TypeError, sqlite3.Error,
           AttributeError, RecursionError)


def _state(directory, store, task):
    """A local crash fence precedes the transport. It cannot prove a send."""
    run = task.get("textExecution")
    if not run:
        step_history.verify_store(store, directory, task)
        if task["state"] == "queued" and not task.get("textAttemptHistory"):
            return "unsent"
        return "unknown"
    receipt = accepted_cost._receipt(directory, run["invocation"])
    prompt = store.text_input(task["id"])
    if (run["scope"] != task_text.scope_of(directory)
            or run["seat"] != task["owner"] or receipt["seat"] != run["seat"]
            or run["action"] != task["goalStep"]["action"] or receipt["action"] != run["action"]
            or hashlib.sha256(prompt.encode()).hexdigest() != run["inputDigest"]):
        return "unknown"
    if (run["status"] == "resource_waiting" and not task.get("textAttemptHistory")
            and "budget" not in receipt and receipt_recovery.retry_safe(receipt, run["invocation"], run["seat"])):
        # Only a matching preflight with no funding witness counts as unsent.
        contract = store.get_task(task["root"])["goalContract"]["contract"]
        images = task_text.authorized_images(directory, contract)
        inputs = [task["owner"], task["goalStep"]["action"], None, prompt,
                  ["image", "text"] if images else ["text"], task["goalStep"]["effort"],
                  gc.allows_subscription(contract)]
        if images:
            inputs.append({"images": [image.fingerprint() for image in images]})
        fingerprint = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        with spend_intent.Evidence(directory) as proof:
            step_history.verify_store(store, directory, task, proof)
            if receipt["fingerprint"] == fingerprint and proof.matches(receipt, task=task, store=store):
                return "unsent"
        return "unknown"
    if (not receipt.get("budget") or not run["dispatchGeneration"]
            or receipt.get("dispatchGeneration") != run["dispatchGeneration"]):
        return "unknown"
    if receipt["state"] == "completed" and run.get("receiptDigest") == gc.digest(receipt):
        goal_review.actual_attempt(receipt)
        task_text.read_output(directory, task, store)
        return "replied"
    # An explicit adapter reply (e.g. refusal) proves submission, not a
    # usable opinion. A timeout or interrupted publication proves neither.
    if (receipt["state"] == "needs_review" and run["status"] == "reconciliation_required"
            and run.get("reconciliationDigest") == gc.digest(receipt)
            and sum(a.get("state") == "response_received" and type(a.get("elapsedMs")) is int
                    and a["elapsedMs"] >= 0 for a in receipt["attempts"]) == 1):
        with spend_intent.Evidence(directory) as proof:
            step_history.verify_store(store, directory, task, proof)
            if proof.matches(receipt, task=task, store=store):
                return "sent"
    return "unknown"


def _verified(config, row, store, root, pair):
    required = {task["id"]: task for task in pair}
    for task in pair:
        required.update(step_proof.prerequisites(store, task))
    step_proof.require(store, config["dataDir"], required.values())
    step_proof.delegated(config, row, root, required, handoff=True)


def project(config, row, planned):
    """No task IDs, prompts, models, result text or finance details leave this function."""
    unknown = dict(planned=planned, unsent=0, sent=0, replied=0, unknown=planned, verifiedPairs=0)
    if not planned:
        return unknown
    try:
        db, directory = config["db"], Path(config["dataDir"])
        store = ChannelTasks.goal_view(db, row["id"])
        root, goal, _ = goal_runner.load_goal(store, row["id"])
        path = goal["delegationBinding"]["config"]
        contract = goal["contract"]
        pairs = decision_rooms.opinion_pairs(contract["steps"])
        if (planned != len(pairs) * 2 or not live(config, row, root, readonly=True)
                or not goal_wakeup.enrollment_matches(goal_wakeup.read_config(path), config, row)
                or not accepted_cost.receipts_match(db, directory, contract, [],
                    unit=row["delegation"]["unit"], keys=set(), goal_id=root["id"], ledger_replans=True)):
            return unknown
        counts = dict(unknown, unknown=0)
        for keys in pairs:
            pair = [store.get_task(goal["stepIds"][key]) for key in keys]
            states = []
            for task in pair:
                try:
                    states.append(_state(directory, store, task))
                except _ERRORS:
                    states.append("unknown")
            for state in states:
                counts[state] += 1
            if states == ["replied", "replied"] and all(t["state"] == "completed" for t in pair):
                try:
                    _verified(config, row, store, root, pair)
                except _ERRORS:
                    continue
                counts["verifiedPairs"] += 1
        if (not goal_wakeup.enrollment_matches(goal_wakeup.read_config(path), config, row)
                or not live(config, row, root, readonly=True)):
            return unknown
        return counts
    except _ERRORS:
        return unknown
