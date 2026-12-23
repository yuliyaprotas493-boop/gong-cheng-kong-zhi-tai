"""Recheck a private text goal against the host's acceptance map and family
attestations. Read only. The host must separately recheck current delegation,
bind the snapshot to the user decision and use the original acceptance API.
"""
from pathlib import Path
import hashlib
import time
from collections import defaultdict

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


def mapped(acceptance, criteria):
    """Host maps each nonblank source line, in order, to an exact artifact check."""
    return (type(criteria) is list and bool(criteria)
            and all(type(item) is dict and set(item) == {"criterion", "contains", "step"}
                    and all(type(s) is str and s.strip() for s in item.values()) for item in criteria)
            and [item["criterion"] for item in criteria] == [s for s in acceptance.splitlines() if s.strip()])


def _check(store, root, task, families, specification, engineering, required):
    run = task["textExecution"]
    review = run["review"]
    evidence = review["modelEvidence"]
    if (not gc.accepted(task) or review["method"] != "model" or run["seat"] != task["owner"]
            or review["reviewer"] == run["seat"] or evidence["decision"] != "approve"
            or evidence["conditions"] != [] or run["invocation"] == evidence["invocation"]
            or hashlib.sha256(store.text_input(task["id"]).encode()).hexdigest() != run["inputDigest"]):
        raise ValueError("unreviewed or changed step")
    output = task_text.read_output(root, task, store)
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
    checks = []
    for line, item in required:
        offset = output.find(item["contains"])
        checks.append(dict(item, line=line, verified=offset >= 0, offset=offset if offset >= 0 else None))
    prior = task.get("textAttemptHistory")
    return dict(verified=all(check["verified"] for check in checks), checks=checks,
                **({"repairHistoryDigest": gc.digest(prior)} if prior else {}),
                taskId=task["id"], taskRevision=task["revision"],
                inputDigest=run["inputDigest"], outputDigest=run["outputDigest"],
                invocation=run["invocation"], reviewInvocation=evidence["invocation"],
                reportDigest=evidence["reportDigest"], reviewer=review["reviewer"],
                author=run["seat"], authorFamily=author, reviewerFamily=reviewer,
                authorModel=evidence["authorModel"]["model"], reviewerModel=evidence["actualModel"]["model"],
                deliveryId=(task.get("engineeringDelivery") or {}).get("deliveryId"))


def verify(db, root, goal_id, *, plan_digest, families, criteria, engineering=None):
    """All artifacts require independent review, including intermediate steps."""
    store = ChannelTasks.goal_view(db, goal_id)
    goal = store.get_task(goal_id)
    current = goal["goalContract"]
    contract = current["contract"]
    ids = current["stepIds"]
    accepted = goal["state"] == "completed" and bool(current.get("acceptanceEvidence"))
    items = {}
    result = dict(ready=False, phase="incomplete", items=items, snapshot=None,
                  revision=goal["revision"], checks=[])
    if (plan_digest != current["digest"] or plan_digest != gc.digest(contract)
            or not (accepted or goal["state"] in ("queued", "waiting")) or time.time() >= contract["expiresAt"]
            or not ids or not mapped(contract["acceptance"], criteria)
            or any(item["step"] not in ids for item in criteria)
            or type(families) is not dict):
        return result
    required = defaultdict(list)
    lines = [i for i, s in enumerate(contract["acceptance"].splitlines(), 1) if s.strip()]
    for line, item in zip(lines, criteria):
        required[item["step"]].append((line, item))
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
        task = store.get_task(ids[key])
        try:
            # A completed parent blocks new actions. This path only reads its
            # direct children, validated above, and can never authorize signing.
            if accepted:
                if store._decision_pending(task["id"]):
                    raise ValueError("unsettled decision")
            else:
                store._require_unblocked_ancestry(store._task_ref(task["id"]))
            items[key] = _check(store, Path(root), task, families, specs.get(task["id"]),
                                engineering, required[key])
        except (ValueError, TypeError, KeyError, OSError, ChannelTaskError, RecursionError):
            items[key] = dict(verified=False, reason="evidence_unverified")
    from decision_rooms import opinion_pairs
    try:
        pairs = opinion_pairs(contract["steps"])
    except ValueError:
        return result
    for left, right in pairs:
        if (items[left]["verified"] and items[right]["verified"]
                and items[left]["authorFamily"] == items[right]["authorFamily"]):
            for key in (left, right):
                items[key] = dict(verified=False, reason="correlated_opinions")
    # Only descendants lose support when a receipt or its attestation changes.
    for _ in range(len(ids)):
        changed = False
        for step in contract["steps"]:
            key = step["key"]
            if "checks" in items[key] and not all(items[k]["verified"] for k in step["dependsOn"]):
                items[key] = dict(verified=False, reason="dependency_unverified")
                changed = True
        if not changed:
            break
    verified = {check["line"] for item in items.values() for check in item.get("checks", []) if check["verified"]}
    result["checks"] = [dict(line=line, step=item["step"], criterion=item["criterion"], verified=line in verified)
                        for line, item in zip(lines, criteria)]
    if len(verified) == len(criteria) and all(item["verified"] for item in items.values()):
        # Signing changes the root revision. Replay the saved pre-signature
        # digest with freshly checked receipts, never with cached check results.
        plan = current.get("acceptancePlanSnapshot") if accepted else gc.plan_snapshot(store, goal)
        if plan:
            result.update(ready=not accepted, phase="user_accepted" if accepted else "waiting_user_acceptance",
                          snapshot=gc.digest([plan, plan_digest, items]))
    return result
