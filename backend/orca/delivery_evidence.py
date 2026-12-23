"""Recheck a private text goal against the host's acceptance map and family
attestations. Read only. The host must separately recheck current delegation,
bind the snapshot to the user decision and use the original acceptance API.
"""
from pathlib import Path
import hashlib
import time

from channel_tasks import ChannelTasks, ChannelTaskError
from channels import goal_contract as gc
import goal_engineering
import goal_review
import task_text


def _family(families, model):
    key = tuple(model[k] for k in ("sourceId", "platform", "model"))
    value = families.get(key)
    if type(value) is not str or value.strip().casefold() in ("", "unknown", "unverified"):
        raise ValueError("missing trusted family attestation")
    return value.strip().casefold()


def _check(store, root, task, families, specification, engineering):
    run = task["textExecution"]
    review = run["review"]
    evidence = review["modelEvidence"]
    if (not gc.accepted(task) or review["method"] != "model" or run["seat"] != task["owner"]
            or review["reviewer"] == run["seat"] or evidence["decision"] != "approve"
            or evidence["conditions"] != [] or run["invocation"] == evidence["invocation"]
            or hashlib.sha256(store.text_input(task["id"]).encode()).hexdigest() != run["inputDigest"]):
        raise ValueError("unreviewed or changed step")
    output = task_text.read_output(root, task)
    goal_review.verify_model_review(store, root, task, output)
    author = _family(families, evidence["authorModel"])
    reviewer = _family(families, evidence["actualModel"])
    if author == reviewer:
        raise ValueError("correlated review")
    if specification is not None:
        if not goal_engineering._record_matches(engineering, specification, task, task["root"]):
            raise ValueError("engineering delivery missing or changed")
    elif "engineeringDelivery" in task:
        raise ValueError("missing engineering policy")
    return dict(verified=True, taskId=task["id"], taskRevision=task["revision"],
                inputDigest=run["inputDigest"], outputDigest=run["outputDigest"],
                invocation=run["invocation"], reviewInvocation=evidence["invocation"],
                reportDigest=evidence["reportDigest"], reviewer=review["reviewer"],
                author=run["seat"], authorFamily=author, reviewerFamily=reviewer,
                authorModel=evidence["authorModel"]["model"], reviewerModel=evidence["actualModel"]["model"],
                deliveryId=(task.get("engineeringDelivery") or {}).get("deliveryId"))


def verify(db, root, goal_id, *, plan_digest, families, criteria, engineering=None):
    """Map each step to its exact instruction or the entire acceptance text.
    Both are in the original review prompt. No inference of semantic coverage.
    Invalid or incomplete inputs never become implicit user acceptance.
    """
    store = ChannelTasks(db)
    goal = store.get_task(goal_id)
    current = goal["goalContract"]
    contract = current["contract"]
    ids = current["stepIds"]
    items = {}
    result = dict(ready=False, phase="incomplete", items=items, snapshot=None,
                  revision=goal["revision"])
    if (plan_digest != current["digest"] or plan_digest != gc.digest(contract)
            or goal["state"] not in ("queued", "waiting") or time.time() >= contract["expiresAt"]
            or type(criteria) is not dict or not ids or not set(criteria).issubset(ids)
            or type(families) is not dict):
        return result
    gc.active_plan_children(store, goal)
    store._require_unblocked_ancestry(store._task_ref(goal_id))
    specs = {}
    if engineering is not None:
        goal_engineering.validate(engineering)
        specs = {spec["taskId"]: spec for spec in goal_engineering.delivery_specs(engineering)}
        if engineering["planDigest"] != plan_digest or not set(specs).issubset(ids.values()):
            return result
    for step in contract["steps"]:
        key = step["key"]
        criterion = criteria.get(key)
        if criterion not in (contract["acceptance"], step["instruction"]):
            items[key] = dict(verified=False, reason="missing_criterion")
            continue
        task = store.get_task(ids[key])
        try:
            store._require_unblocked_ancestry(store._task_ref(task["id"]))
            checked = _check(store, Path(root), task, families, specs.get(task["id"]), engineering)
            items[key] = dict(checked, criterion=criterion)
        except (ValueError, TypeError, KeyError, OSError, ChannelTaskError, RecursionError):
            items[key] = dict(verified=False, reason="evidence_unverified")
    # Only descendants lose support when a receipt or its attestation changes.
    for _ in range(len(ids)):
        changed = False
        for step in contract["steps"]:
            key = step["key"]
            if items[key]["verified"] and not all(items[k]["verified"] for k in step["dependsOn"]):
                items[key] = dict(verified=False, reason="dependency_unverified")
                changed = True
        if not changed:
            break
    if all(item["verified"] for item in items.values()):
        snapshot = gc.digest([gc.plan_snapshot(store, goal), plan_digest, items])
        result.update(ready=True, phase="waiting_user_acceptance", snapshot=snapshot)
    return result
