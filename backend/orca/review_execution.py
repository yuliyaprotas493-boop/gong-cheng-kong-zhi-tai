"""One independent model review. Claims, I/O and evidence have separate lifetimes."""
from contextlib import nullcontext
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import time
import step_history

from channel_tasks import BlockedError, ChannelTaskError, ChannelTasks
from channels import goal_contract as gc
import dispatch_fence as fence
import goal_review as review
import model_resources as mr
import resource_config as cfg
import review_families as families
import task_text as tt


@dataclass(frozen=True)
class Claim:
    marker: dict
    previous: bool
    author: str
    prompt: str
    input_digest: str
    subscription: bool
    spend_scope: object
    bindings: list
    cancel: object
    slot: object = None


def prompt_for(prompt_input, output, run, *, contract_files=None):
    marker = run.get("autoReview") or {}
    reviewer = marker.get("reviewer", "menxia.1")
    if marker and (reviewer, marker.get("action")) not in review.REVIEWERS:
        raise BlockedError("unknown review seat")
    if marker and "contextVersion" not in marker:
        # Pre-scope evidence is reconstructed locally only. execute() must
        # never give the original full input to a client, even on a retry.
        return review._render_review(json.loads(prompt_input), output, run["outputDigest"])
    if marker and (type(marker["contextVersion"]) is not int or marker["contextVersion"] != 1):
        raise BlockedError("unknown review scope")
    return review.review_prompt(prompt_input, output, run["outputDigest"], reviewer, contract_files=contract_files)


def check_task(store, root, task):
    run = task.get("textExecution") or {}
    if task.get("goalStep") is None or task["state"] not in ("queued", "waiting") or run.get("status") != "review_required":
        raise BlockedError("only a current unreviewed goal text result is eligible")
    store._text_guard(task, run.get("seat"))
    blocker = gc.launch_blocker(store, task, claiming=False)
    if blocker:
        raise BlockedError(blocker)
    goal = store.get_task(task["root"])
    prompt_input = store.text_input(task["id"])
    if hashlib.sha256(prompt_input.encode()).hexdigest() != run.get("inputDigest"):
        raise BlockedError("task input changed")
    output = tt.read_output(root, task, store)
    author_receipt = json.loads((Path(root) / "resource-receipts" / (run["invocation"] + ".json")).read_text())
    if "receiptDigest" in run and gc.digest(author_receipt) != run["receiptDigest"]:
        raise BlockedError("author receipt changed")
    author = review.actual_attempt(author_receipt)
    prompt = prompt_for(prompt_input, output, run, contract_files=goal["goalContract"]["contract"].get("contextFiles"))
    return goal, run, author, prompt


def save_marker(store, task, marker):
    task = store._task_ref(task["id"])
    store._touch(task)
    marker["claimRevision"] = task["revision"]
    task["textExecution"]["autoReview"] = marker
    store.save()
    return task["revision"]


def prepare(store, valid, *, db, root, task_id, expected, plan, wave, allocation, recovering=False):
    if not valid:
        raise BlockedError("automatic enrollment changed")
    registry, index, _, generation = plan
    task = store.get_task(task_id)
    store._check_text_revision(task, expected)
    goal, run, author, prompt = check_task(store, root, task)
    contract = goal["goalContract"]["contract"]
    subscription = gc.allows_subscription(contract)
    if not review.due(task):
        return {"state": run["autoReview"]["status"], "attempted": False}
    marker = run.get("autoReview")
    previous = marker is not None
    if recovering and (not previous or marker.get("status") != "claimed" or allocation is not None):
        raise BlockedError("no original review claim")
    identity = dict(outputDigest=run["outputDigest"], promptDigest=hashlib.sha256(prompt.encode()).hexdigest(),
                    authorInvocation=run["invocation"], authorModel=author, scope=tt.scope_of(root))
    if previous:
        if (any(marker.get(k) != v for k, v in identity.items())
                or (marker.get("reviewer"), marker.get("action")) not in review.REVIEWERS):
            raise BlockedError("review identity changed; reconcile")
        if marker.get("status") == "claimed" and (
                marker.get("claimRevision") != task["revision"] or marker.get("rootRevision") != goal["revision"]
                or marker.get("dispatchGeneration") != generation):
            marker["status"] = "reconciliation_required"
            save_marker(store, task, marker)
            return {"state": marker["status"], "attempted": False}
    else:
        marker = dict(identity, contextVersion=1, reviewer="menxia.1", action="review", invocation=step_history.slot(db, contract, task, review=True).invocation)
    reviewer, action = marker["reviewer"], marker["action"]
    key = families.route_key(families.current(db, goal), author)
    bindings = review.routes(registry, index, reviewer, key, allow_subscription=subscription)
    if not mr.org.permits(reviewer, action, author_seat=run["seat"]):
        return {"state": "review_unconfigured", "attempted": False}
    if not bindings and "delegationBinding" in goal["goalContract"] and marker.get("status") != "claimed":
        return {"state": "resource_waiting", "reason": "independent_review_required", "attempted": False}
    if not previous and not bindings:
        return {"state": "review_unconfigured", "attempted": False}
    if allocation is not None:
        # A parallel reviewer is restricted to one explicit, pre-reserved
        # department binding and cannot spill into a different funding pool.
        chosen, _, admission = allocation
        if (previous or chosen not in bindings or chosen not in registry["agentPool"]["bindings"]
                or admission.pool != index[chosen["sourceId"]]["quotaPool"]):
            raise BlockedError("review assignment changed")
        bindings = [chosen]
        if not tt.spend_intent.current_policy(root, admission.revision):
            return {"state": "resource_waiting", "reason": "configuration_changed", "attempted": False}
    if recovering:
        # This existing claim is solely for local verification. Do not touch
        # revisions, allocate a second budget hold or issue a fresh call.
        return Claim(dict(marker), True, run["seat"], prompt, run["inputDigest"],
                     subscription, None, bindings, None)
    marker.update(status="claimed", rootRevision=goal["revision"], dispatchGeneration=generation)
    marker.pop("retryAfter", None)
    marker.pop("fallbackDigest", None)
    cancel = wave.cancellations.probe(task_id) if wave else store.cancellation_check(task_id)
    # save_marker installs the marker in the task. Never let a worker mutate
    # its published copy when interpreting a reply or retrying a conflict.
    save_marker(store, task, marker)
    return Claim(dict(marker), previous, run["seat"], prompt, run["inputDigest"], subscription,
                 mr.spend_account.stages.task_allocation(mr.spend_account.scope(db, contract), task, review=True),
                 bindings, cancel, step_history.slot(db, contract, task, review=True, marker=marker))


def still_current(store, root, task_id, claim):
    task = store.get_task(task_id)
    goal, run, author, prompt = check_task(store, root, task)
    if "intentMaterials" in goal["goalContract"]:
        from intent_materials import require_current
        require_current(store.path, goal["goalContract"])
    marker = claim.marker
    return (task["revision"] == marker["claimRevision"] and goal["revision"] == marker["rootRevision"]
            and run["seat"] == claim.author and run.get("autoReview") == marker
            and run["invocation"] == marker["authorInvocation"] and author == marker["authorModel"]
            and prompt == claim.prompt and gc.allows_subscription(goal["goalContract"]["contract"]) == claim.subscription)


def fingerprint(marker, seat, prompt, subscription):
    request = [marker["reviewer"], marker["action"], seat, prompt, ["text"], "max", subscription]
    return hashlib.sha256(json.dumps(request, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def verdict_for(rec, claim):
    marker = claim.marker
    actual = review.actual_attempt(rec)
    if (rec.get("invocation") != marker["invocation"] or rec.get("seat") != marker["reviewer"]
            or rec.get("action") != marker["action"]
            or rec.get("fingerprint") != fingerprint(marker, claim.author, claim.prompt, claim.subscription)
            or not any(all(b[k] == actual[k] for k in ("sourceId", "platform", "model")) for b in claim.bindings)
            or rec.get("dispatchGeneration") != marker["dispatchGeneration"]):
        raise BlockedError("review receipt does not match this claim")
    if any(a.get("state") == "response_received" and a.get("protocol") == "ag-ui"
           and a.get("modelVerified") is not True for a in rec["attempts"]):
        raise ValueError("missing reviewer model identity")
    verdict = review.decision(rec.get("output"))
    author = marker["authorModel"]
    if review.model_id(actual["model"]) == review.model_id(author["model"]):
        raise ValueError("reviewer model identity equals author model")
    evidence = {"invocation": marker["invocation"], "receiptDigest": gc.digest(rec), "actualModel": actual,
                "authorModel": author, "decision": verdict["decision"], "conditions": verdict["conditions"],
                "reportDigest": hashlib.sha256(rec["output"].encode()).hexdigest(), "familyVerified": False}
    return verdict, evidence


def finish(store, valid, *, root, task_id, claim, rec):
    marker = dict(claim.marker)
    task = store.get_task(task_id)
    active = store.get_task(task["root"])
    revision = marker["claimRevision"]
    store._check_text_revision(task, revision)
    store._text_guard(task, claim.author)
    run = task["textExecution"]
    if (active["revision"] != marker["rootRevision"] or run["status"] != "review_required"
            or run.get("autoReview") != marker or run.get("invocation") != marker["authorInvocation"]
            or hashlib.sha256(store.text_input(task_id).encode()).hexdigest() != claim.input_digest):
        raise BlockedError("review result is stale")
    rec = tt.spend_intent.replay(root, rec, task=task, store=store, review=True, adopting=True)
    if rec.get("state") == "resource_waiting":
        marker.update(status="resource_waiting", retryAfter=time.time() + active["goalContract"]["contract"]["retryDelaySec"])
    elif rec.get("state") != "completed" or not valid or gc.launch_blocker(store, task, claiming=False):
        marker["status"] = "reconciliation_required"
    else:
        try:
            verdict, evidence = verdict_for(rec, claim)
            evidence["familyVerified"] = families.verify(store, active, task, root, rec,
                                                        evidence["authorModel"], evidence["actualModel"])
        except (BlockedError, ValueError, TypeError, KeyError, RecursionError):
            marker["status"] = "invalid_review"
        else:
            if not still_current(store, root, task_id, claim):
                raise BlockedError("review input changed")
            row = store.record_text_review(task_id, reviewer=marker["reviewer"], output_digest=marker["outputDigest"],
                approved=verdict["decision"] == "approve", evidence=verdict["evidence"],
                expected_revision=revision, model_evidence=evidence)
            return ({"state": row["textExecution"]["status"], "attempted": True,
                     "decision": verdict["decision"]}, evidence["actualModel"])
    if marker["status"] in ("invalid_review", "resource_waiting"):
        marker["fallbackDigest"] = gc.digest(rec)
    save_marker(store, task, marker)
    return {"state": marker["status"], "attempted": True}, None


def record_duty(root, registry, index, marker, actual, verdict):
    reviewer = marker["reviewer"]
    if reviewer != "menxia.1":
        return
    for binding in registry["seats"][reviewer]["bindings"]:
        if all(binding[k] == actual[k] for k in ("sourceId", "platform", "model")):
            try:
                for duty in (("review", "reject") if verdict == "reject" else ("review",)):
                    mr.continuity.record_duty(mr, root, reviewer, binding, index[binding["sourceId"]],
                                              duty, marker["invocation"], True, verdict)
            except OSError:
                mr.continuity.warn_evidence_once("duty write")  # Review already committed.
            break


def execute(db, root, task_id, expected, factory, guard, wave, allocation):
    root = Path(root).resolve()
    if wave and (wave.root != root or wave.db != Path(db).resolve() or wave.guard is not guard):
        raise BlockedError("review wave changed")
    with mr.lock(tt.task_lock(db, task_id)):
        plan = wave.resources if wave else fence.snapshot(root, mr, cfg, guard)
        registry, index, config_revision, generation = plan

        def claim_current(store, valid):
            task = store.get_task(task_id)
            tt.check_goal_access(db, store.get_task(task["root"])["goalContract"], guard, store, root)
            return prepare(store, valid, db=db, root=root, task_id=task_id, expected=expected,
                           plan=plan, wave=wave, allocation=allocation)

        if wave:
            claim = wave.call("claim", task_id, claim_current, generation)
        else:
            with fence.commit(root, mr, cfg, generation, guard) as valid:
                claim = claim_current(ChannelTasks(db), valid)
        if not isinstance(claim, Claim):
            return claim
        marker = claim.marker
        if claim.slot and claim.slot.binding:
            claim.slot.publish()
        receipt_path = root / "resource-receipts" / (marker["invocation"] + ".json")

        def authorized():
            def matches(store):
                return still_current(store, root, task_id, claim)
            if wave:
                return wave.call("authorize", task_id, matches, generation)
            return (fence.current(root, config_revision, generation, guard) and matches(ChannelTasks(db))
                    and fence.matches(root, mr, cfg, generation, guard))

        if "contextVersion" not in marker:
            from review_recovery import _read
            rec = _read(root, marker)
            if rec.get("state") != "completed":
                rec = {"state": "unverified_legacy_receipt"}
        elif claim.previous and not receipt_path.exists():
            rec = {"state": "missing_receipt"}
        else:
            rec = mr.run_bound(root, index, claim.bindings, marker["invocation"], claim.prompt,
                seat=marker["reviewer"], action=marker["action"], author=claim.author, effort="max",
                allow_subscription=claim.subscription, factory=factory, before_prompt=authorized,
                cancel_check=claim.cancel, spend_scope=claim.spend_scope, dispatch_generation=generation,
                **({"worker_id": allocation[1], "admission": allocation[2]} if allocation else {}))

        def record(store, valid):
            return finish(store, valid, root=root, task_id=task_id, claim=claim, rec=rec)

        try:
            if wave:
                result, actual = wave.call("receipt", task_id, record, generation)
            else:
                with fence.commit(root, mr, cfg, generation, guard) as valid:
                    result, actual = record(ChannelTasks(db), valid)
        except (ChannelTaskError, ValueError, OSError, KeyError, TypeError):
            return {"state": "stale_receipt", "attempted": True}
        if actual:
            record_duty(root, registry, index, marker, actual, result["decision"])
        return result


def check_recorded_charge(root, task, store, proof):
    from accepted_cost import _receipt
    run = task["textExecution"]
    marker = run["autoReview"]
    evidence = run["review"]["modelEvidence"]
    receipt = _receipt(Path(root), marker["invocation"])
    if (receipt.get("state") != "completed" or marker.get("scope") != tt.scope_of(root)
            or marker.get("status") != "recorded" or marker.get("authorInvocation") != run["invocation"]
            or marker["invocation"] != evidence["invocation"]
            or "receiptDigest" in evidence and gc.digest(receipt) != evidence["receiptDigest"]
            or tt.spend_intent.replay(root, receipt, task=task, store=store, review=True, proof=proof) is not receipt):
        raise BlockedError("unverified reviewer budget history")
    return receipt


def verify_evidence(store, root, task, output, proof=None):
    """The reviewer must attest this exact output and the stored decision."""
    run = task["textExecution"]
    marker = run["autoReview"]
    result = run["review"]
    evidence = result["modelEvidence"]
    task_id = task["id"]
    active = store.get_task(task["root"])
    contract = active["goalContract"]["contract"]
    prompt = prompt_for(store.text_input(task_id), output, run, contract_files=contract.get("contextFiles"))
    expected = fingerprint(marker, run["seat"], prompt, gc.allows_subscription(contract))
    from accepted_cost import _receipt
    author_receipt = _receipt(Path(root), run["invocation"])
    with nullcontext(proof) if proof is not None else tt.spend_intent.Evidence(root) as snapshot:
        receipt = check_recorded_charge(root, task, store, snapshot)
        if tt.spend_intent.replay(root, author_receipt, task=task, store=store, proof=snapshot) is not author_receipt:
            raise BlockedError("unverified author budget history")
    author = review.actual_attempt(author_receipt)
    actual = review.actual_attempt(receipt)
    verdict = review.decision(receipt.get("output"))
    if (result.get("reviewer") != marker.get("reviewer") or marker.get("authorModel") != author
            or (marker.get("reviewer"), marker.get("action")) not in review.REVIEWERS
            or not mr.org.permits(marker["reviewer"], marker["action"], author_seat=run["seat"])
            or marker.get("promptDigest") != hashlib.sha256(prompt.encode()).hexdigest()
            or marker.get("outputDigest") != run.get("outputDigest")
            or receipt.get("seat") != marker["reviewer"]
            or receipt.get("action") != marker["action"] or author_receipt.get("action") != run.get("action")
            or receipt.get("dispatchGeneration") != marker.get("dispatchGeneration")
            or "receiptDigest" in run and gc.digest(author_receipt) != run["receiptDigest"]
            or receipt.get("fingerprint") != expected or evidence.get("authorModel") != author
            or evidence.get("actualModel") != actual or review.model_id(actual["model"]) == review.model_id(author["model"])
            or evidence.get("reportDigest") != hashlib.sha256(receipt["output"].encode()).hexdigest()
            or verdict["decision"] != evidence["decision"] or verdict["conditions"] != evidence["conditions"]
            or verdict["evidence"].strip() != result["evidence"]):
        raise BlockedError("review evidence changed; reconcile before committing")
    if run.get("status") == "review_recorded":
        families.verify(store, active, task, root, receipt, author, actual)
