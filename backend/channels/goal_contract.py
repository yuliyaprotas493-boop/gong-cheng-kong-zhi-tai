"""Authorized immutable text-goal contracts in the existing channel ledger.

Planning is supplied by the trusted host (Muse/operator); these checks are
execution rules, not a template for how a model must think. Version one only.
"""
import hashlib
import json
import math
import re
import time

# Text output only: no tool execution, publication or metered authorization.
TEXT_ACTIONS = frozenset({"strategy", "plan", "decompose", "research", "document", "communicate", "skills", "budget", "patrol", "risk_report", "operations_report"})
KEY = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def validate(contract, permits):
    fields = {"requestId", "authorizationRef", "originalInput", "objective", "boundaries",
              "acceptance", "expiresAt", "maxDispatches", "retryDelaySec", "steps"}
    if not isinstance(contract, dict) or not fields <= set(contract) <= fields | {"allowSubscription", "contextFiles", "images", "imageScope"}:
        raise ValueError("invalid goal contract fields")
    files = contract.get("contextFiles", {})
    if (not isinstance(files, dict) or len(files) > 16 or
            any(not isinstance(k, str) or not re.fullmatch(r"[a-z_]+(?:[.][1-9][0-9]*)?/[A-Za-z0-9_-]+[.](md|txt)", k)
                or not isinstance(v, str) for k,v in files.items())
            or sum(len(v.encode()) for v in files.values()) > 65536):
        raise ValueError("invalid scoped text context")
    images = contract.get("images", [])
    if (not isinstance(images, list) or len(images) > 4
            or any(not isinstance(i, dict) or set(i) != {"id","sha256","mimeType","bytes","width","height"}
                   or not isinstance(i.get("id"), str) or not re.fullmatch(r"[0-9a-f]{32}", i["id"])
                   or not isinstance(i.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", i["sha256"])
                   or i.get("mimeType") not in ("image/png","image/jpeg")
                   or type(i.get("bytes")) is not int or not 1 <= i["bytes"] <= 4*1024*1024
                   or type(i.get("width")) is not int or not 1 <= i["width"] <= 8192
                   or type(i.get("height")) is not int or not 1 <= i["height"] <= 8192
                   or i["width"] * i["height"] > 20_000_000 for i in images)
            or sum(i.get("bytes", 0) for i in images if isinstance(i, dict)) > 8*1024*1024):
        raise ValueError("invalid image references")
    if len({image["id"] for image in images}) != len(images):
        raise ValueError("duplicate image references")
    if ((images and (not isinstance(contract.get("imageScope"), str)
                     or not re.fullmatch(r"[0-9a-f]{64}", contract["imageScope"])))
            or (not images and "imageScope" in contract)):
        raise ValueError("missing image authorization scope")
    if "allowSubscription" in contract and type(contract["allowSubscription"]) is not bool:
        raise ValueError("explicit boolean subscription authorization required")
    if not isinstance(contract["requestId"], str) or not KEY.fullmatch(contract["requestId"]):
        raise ValueError("invalid request ID")
    for k in ("authorizationRef", "originalInput", "objective", "boundaries", "acceptance"):
        if not isinstance(contract[k], str) or not contract[k].strip():
            raise ValueError("missing goal field: " + k)
    if (type(contract["expiresAt"]) not in (int, float) or not math.isfinite(contract["expiresAt"])
            or type(contract["maxDispatches"]) is not int or not 1 <= contract["maxDispatches"] <= 10000
            or type(contract["retryDelaySec"]) is not int or not 30 <= contract["retryDelaySec"] <= 86400):
        raise ValueError("invalid bounded execution policy")
    steps = contract["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 100:
        raise ValueError("expected 1–100 explicit text steps")
    by_key = {}
    for s in steps:
        if not isinstance(s, dict) or set(s) != {"key", "seat", "action", "instruction", "effort", "dependsOn"}:
            raise ValueError("invalid step fields")
        if any(not isinstance(s[k], str) or not s[k].strip() for k in ("key", "seat", "action", "instruction", "effort")):
            raise ValueError("invalid step text")
        if not KEY.fullmatch(s["key"]) or s["key"] in by_key:
            raise ValueError("duplicate or invalid step key")
        if s["action"] not in TEXT_ACTIONS or not permits(s["seat"], s["action"]):
            raise ValueError("step is outside bounded text role")
        deps = s["dependsOn"]
        if not isinstance(deps, list) or any(not isinstance(k, str) for k in deps) or len(set(deps)) != len(deps):
            raise ValueError("invalid dependencies")
        by_key[s["key"]] = s
    if any(k not in by_key for s in steps for k in s["dependsOn"]):
        raise ValueError("dependency outside this goal")
    remaining = set(by_key)
    while remaining:
        ready = {k for k in remaining if not remaining.intersection(by_key[k]["dependsOn"])}
        if not ready:
            raise ValueError("dependency cycle")
        remaining -= ready
    if contract["maxDispatches"] < len(steps):
        raise ValueError("dispatch cap below minimum step count")


def allows_subscription(contract):
    """Legacy contracts are free-only; no implicit authority from route config."""
    return contract.get("allowSubscription") is True


def accepted(task):
    run = task.get("textExecution") or {}
    review = run.get("review") or {}
    output = task.get("result")
    return (task["state"] == "completed" and run.get("status") == "accepted"
            and isinstance(output, str) and bool(output.strip())
            and hashlib.sha256(output.encode()).hexdigest() == run.get("outputDigest")
            and review.get("approved") is True and review.get("outputDigest") == run.get("outputDigest"))


def active_plan_children(store, root):
    """The active plan and explicitly retired unstarted history share one tree."""
    goal = root["goalContract"]
    ids, retired = goal.get("stepIds"), goal.get("retiredStepIds", [])
    if (not isinstance(ids, dict) or set(ids) != {s["key"] for s in goal["contract"]["steps"]}
            or not isinstance(retired, list) or len(set(retired)) != len(retired)
            or len(set(ids.values())) != len(ids) or set(ids.values()) & set(retired)):
        raise ValueError("invalid active/retired goal plan")
    children = store.children_of(root["id"])
    if set(ids.values()) | set(retired) != {t["id"] for t in children}:
        raise ValueError("goal children differ from authorized plan")
    by_id = {t["id"]: t for t in children}
    for tid in retired:
        row = by_id[tid]
        if row["state"] != "cancelled" or row.get("textExecution") is not None or row.get("goalStep", {}).get("retired") is not True:
            raise ValueError("retired step must have no execution and remain cancelled")
    return [t for t in children if t["id"] in ids.values()]


def plan_snapshot(store, root):
    """Fence changes to any child or decision, not only the root revision."""
    children = store.children_of(root["id"])
    ids = {root["id"], *(t["id"] for t in children)}
    decisions = [a for a in store._data["attention"].values() if a.get("task_id") in ids]
    return digest([root, children, store.get_channel(root["channel_id"]), decisions])


def frozen_step(store, task):
    """Only untouched queued/cancelled steps can be replaced or retired."""
    return (task.get("textExecution") is not None or bool(task.get("textAttemptHistory")) or task["state"] not in ("queued", "cancelled")
            or bool(store._open_attention_for(task["id"])))


def repair_due(task, limit):
    if type(limit) is not int or not 1 <= limit <= 3:
        return False
    run = task.get("textExecution") or {}
    review = run.get("review") or {}
    evidence = review.get("modelEvidence") or {}
    marker = run.get("autoReview") or {}
    return (task.get("goalStep") is not None and task["state"] == "paused"
            and run.get("status") == "review_rejected" and run.get("repairRevision") == task["revision"]
            and review.get("approved") is False and review.get("outputDigest") == run.get("outputDigest")
            and evidence.get("decision") in ("conditional", "reject") and marker.get("status") == "recorded"
            and marker.get("invocation") == evidence.get("invocation")
            and len(task.get("textAttemptHistory", [])) < limit)


def repair_blocker(store, task, limit):
    if not repair_due(task, limit):
        return "repair_not_authorized_or_exhausted"
    blocker = launch_blocker(store, task)
    if blocker:
        return blocker
    if store._open_attention_for(task["id"]) or store._decision_pending(task["root"]):
        return "repair_attention_pending"
    root = store._task_ref(task["root"])
    goal = root["goalContract"]
    needed = 1 + sum(1 for node in active_plan_children(store, root)
                     if node["id"] != task["id"] and node["state"] not in ("completed", "cancelled")
                     and (not node.get("textExecution") or node["textExecution"].get("status") == "resource_waiting"))
    if goal["dispatchCount"] + needed > goal["contract"]["maxDispatches"]:
        return "insufficient_remaining_dispatches"
    return None


def manual_repair_due(task, limit):
    if type(limit) is not int or not 1 <= limit <= 3:
        return False
    run = task.get("textExecution") or {}
    review = run.get("review") or {}
    method = review.get("method", "model" if review.get("modelEvidence") else "operator")
    return (task.get("goalStep") is not None and task["state"] == "paused"
            and run.get("status") == "review_rejected" and run.get("repairRevision") == task["revision"]
            and review.get("approved") is False and review.get("outputDigest") == run.get("outputDigest")
            and method == "operator" and not review.get("modelEvidence")
            and isinstance(review.get("reviewer"), str) and isinstance(review.get("evidence"), str)
            and bool(review["evidence"].strip()) and len(task.get("textAttemptHistory", [])) < limit)


def manual_repair_blocker(store, task, limit):
    if not manual_repair_due(task, limit):
        return "manual_repair_not_authorized_or_exhausted"
    blocker = launch_blocker(store, task)
    if blocker:
        return blocker
    if store._open_attention_for(task["id"]) or store._decision_pending(task["root"]):
        return "repair_attention_pending"
    root = store._task_ref(task["root"])
    goal = root["goalContract"]
    needed = 1 + sum(1 for node in active_plan_children(store, root)
                     if node["id"] != task["id"] and node["state"] not in ("completed", "cancelled")
                     and (not node.get("textExecution") or node["textExecution"].get("status") == "resource_waiting"))
    if goal["dispatchCount"] + needed > goal["contract"]["maxDispatches"]:
        return "insufficient_remaining_dispatches"
    return None


def step_context(store, task):
    step = task.get("goalStep")
    if step is None:
        return None
    root = store._task_ref(task["root"])
    goal = root.get("goalContract") or {}
    contract = goal.get("contract") or {}
    if (goal.get("version") != step.get("goalVersion") or goal.get("digest") != digest(contract)
            or goal.get("channelBriefDigest") != digest(store._channel_ref(root["channel_id"])["instructions"])
            or root["id"] != task["parent"] or goal.get("stepIds", {}).get(step.get("key")) != task["id"]):
        raise ValueError("goal contract mismatch")
    plan = next((s for s in contract["steps"] if s["key"] == step["key"]), None)
    if (plan is None or step.get("action") != plan["action"] or step.get("effort") != plan["effort"]
            or task["owner"] != plan["seat"] or task["instruction"] != plan["instruction"]
            or step.get("dependencyIds") != [goal["stepIds"][k] for k in plan["dependsOn"]]):
        raise ValueError("step authorization changed")
    dependencies = []
    for tid in step["dependencyIds"]:
        dep = store._task_ref(tid)
        if dep["root"] != root["id"] or not accepted(dep):
            raise ValueError("dependency not accepted: " + tid)
        dependencies.append({"taskId": tid, "instruction": dep["instruction"], "output": dep["result"]})
    department = task["owner"].split(".")[0]
    files = {k:v for k,v in contract.get("contextFiles", {}).items()
             if k.split("/")[0] in (department, task["owner"], "shared")}
    return root, goal, {**({"contextFiles": files} if files else {}),
                         "version": goal["version"], "originalInput": contract["originalInput"],
                         "objective": contract["objective"], "boundaries": contract["boundaries"],
                         "acceptance": contract["acceptance"], "dependencies": dependencies,
                         **({"images": contract["images"]} if contract.get("images") else {})}


def launch_blocker(store, task, *, now=None, claiming=True):
    if task.get("goalContract") is not None:
        return "goal_root_not_executable"
    if task.get("goalStep") is None:
        return None
    try:
        root, goal, _ = step_context(store, task)
        if root["state"] not in ("queued", "waiting"):
            return "goal_not_active"
        now = time.time() if now is None else now
        if now >= goal["contract"]["expiresAt"]:
            return "goal_expired"
        if claiming and goal["dispatchCount"] >= goal["contract"]["maxDispatches"]:
            return "goal_dispatch_limit"
        run = task.get("textExecution") or {}
        if claiming and run.get("status") == "resource_waiting" and now < run.get("retryAfter", 0):
            return "resource_backoff"
    except (KeyError, TypeError, ValueError):
        return "goal_or_dependency_unverified"
    return None
