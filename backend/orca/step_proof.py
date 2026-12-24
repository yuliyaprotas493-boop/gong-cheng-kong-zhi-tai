"""Fresh receipt checks for local signing, dependent work and minimal handoff."""
import hashlib
from pathlib import Path

from channel_tasks import BlockedError, ChannelTaskError
from channels import goal_contract as gc


def _check(store, directory, task, proof):
    import goal_review
    import task_text
    run = task["textExecution"]
    review = run["review"]
    if (not gc.accepted(task) or run["seat"] != task["owner"] or review["reviewer"] == run["seat"]
            or run["action"] != task["goalStep"]["action"]
            or not isinstance(review.get("evidence"), str) or not review["evidence"].strip()
            or not task_text.mr.org.permits(review["reviewer"], "review", author_seat=run["seat"])
            or hashlib.sha256(store.text_input(task["id"]).encode()).hexdigest() != run["inputDigest"]):
        raise ValueError("current accepted step required")
    output = task_text.read_output(directory, task, store, proof)
    if output != task["result"]:
        raise ValueError("result changed")
    if review.get("method") == "model":
        goal_review.verify_model_review(store, directory, task, output, proof)
    elif (review.get("method") != "operator" or "modelEvidence" in review
          or "delegationBinding" in store.get_task(task["root"])["goalContract"]):
        raise ValueError("unsupported review method")


def require(store, directory, tasks):
    """Use the caller's snapshot. Each receipt must match its original data directory."""
    try:
        location = Path(directory).resolve()
        from spend_intent import Evidence
        with Evidence(location) as proof:
            for task in tasks:
                _check(store, location, task, proof)
    except (ChannelTaskError, OSError, TypeError, KeyError, ValueError, RecursionError):
        raise BlockedError("accepted step receipt or review changed") from None


def current(store, directory, tasks):
    try:
        require(store, directory, tasks)
        return True
    except BlockedError:
        return False


def prerequisites(store, task):
    """Verify transitive prerequisites without forwarding their private inputs."""
    refs = list((task.get("goalStep") or {}).get("dependencyIds", []))
    root = store.get_task(task["root"])
    goal = root["goalContract"]
    required = {}
    while refs:
        tid = refs.pop()
        if tid in required:
            continue
        dependency = store.get_task(tid)
        if (dependency["root"] != root["id"] or tid == task["id"]
                or goal["stepIds"].get(dependency["goalStep"]["key"]) != tid):
            raise BlockedError("inconsistent dependency")
        required[tid] = dependency
        refs.extend(dependency["goalStep"]["dependencyIds"])
    return required


def dependencies(db, directory, store, task, *, handoff=False):
    if not (task.get("goalStep") or {}).get("dependencyIds") and not handoff:
        return
    root = store.get_task(task["root"])
    goal = root["goalContract"]
    required = prerequisites(store, task)
    require(store, directory, required.values())
    if "delegationBinding" not in goal:
        return
    from delegated_goal import require_enrollment
    config, row = require_enrollment(db, root)
    delegated(config, row, root, required, handoff=handoff)


def delegated(config, row, root, required, *, handoff=False):
    from accepted_cost import receipts_match
    from decision_rooms import opinion_pairs
    from delivery_evidence import verify, _family
    db, directory = config["db"], config["dataDir"]
    goal = root["goalContract"]
    rule = row["delegation"]
    calls = []
    families = {tuple(v[:3]): v[3] for v in rule["families"]}
    authors = {}
    keys = {dep["goalStep"]["key"] for dep in required.values()}
    for dep in required.values():
        run = dep["textExecution"]
        if run["review"]["method"] != "model":
            raise BlockedError("model review required for delegated dependency")
        attestation = run["review"]["modelEvidence"]
        author = _family(families, attestation["authorModel"])
        if author == _family(families, attestation["actualModel"]):
            raise BlockedError("correlated dependency review")
        authors[dep["goalStep"]["key"]] = author
        calls.extend([run["invocation"], run["autoReview"]["invocation"]])
    for left, right in opinion_pairs(goal["contract"]["steps"]):
        if left in authors and right in authors and authors[left] == authors[right]:
            raise BlockedError("correlated dependency opinions")
    if not receipts_match(db, directory, goal["contract"], calls, unit=rule["unit"], keys=keys, goal_id=root["id"], ledger_replans=True):
        raise BlockedError("dependent or planning charge unverified")
    # require() has already checked the immutable output against task.result.
    # Keep intermediate dispatch subject to the same literal checks as signing.
    outputs = {dep["goalStep"]["key"]: dep["result"] for dep in required.values()}
    if any(c["step"] in outputs and c["contains"] not in outputs[c["step"]] for c in rule["criteria"]):
        raise BlockedError("dependency missing required output text")
    if handoff and keys:
        proof = verify(db, config["dataDir"], root["id"], plan_digest=row["approvedPlan"],
                       families=families, criteria=rule["criteria"])
        if any(not proof["items"].get(k, {}).get("verified") for k in keys):
            raise BlockedError("handoff requires verified dependencies")
