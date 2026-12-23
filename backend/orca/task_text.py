#!/usr/bin/env python3
"""Local operator bridge: one channel task, one durable bounded-text invocation.

Uses the existing channel ledger and resource receipts. No background runner,
external tool permissions, authenticated remote API or claim of real review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

from contextlib import ExitStack, nullcontext
import pool_capacity
import spend_intent
import dispatch_fence as fence
import model_resources as mr
import resource_config as cfg
from channel_tasks import ChannelTasks, ChannelTaskError, BlockedError, RevisionConflictError
from receipt_recovery import recover_claim, retry_safe
from channels import goal_contract
import step_history


def scope_of(root):
    return hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()


def task_lock(db, task_id):
    db = Path(db).resolve()
    return db.parent / (db.name + ".text-locks") / (hashlib.sha256(task_id.encode()).hexdigest() + ".lock")


def read_output(root, task, store=None, proof=None):
    step_history.verify_store(store, root, task)
    run = task.get("textExecution", {})
    if run.get("scope") != scope_of(root) or not mr.identifier(run.get("invocation")):
        raise BlockedError("resource receipt directory changed or invocation missing")
    receipt = json.loads((Path(root) / "resource-receipts" / (run["invocation"] + ".json")).read_text())
    if not isinstance(receipt, dict):
        raise BlockedError("invalid receipt")
    output = receipt.get("output")
    if (receipt.get("invocation") != run["invocation"] or receipt.get("seat") != run["seat"]
            or receipt.get("action") != run.get("action")
            or "receiptDigest" in run and goal_contract.digest(receipt) != run["receiptDigest"]
            or receipt.get("dispatchGeneration") != run.get("dispatchGeneration")
            or ("receiptFingerprint" in run and receipt.get("fingerprint") != run["receiptFingerprint"])
            or receipt.get("state") != "completed" or not isinstance(output, str)
            or hashlib.sha256(output.encode()).hexdigest() != run.get("outputDigest")):
        raise BlockedError("receipt output changed or is unverified")
    with nullcontext(proof) if proof is not None else spend_intent.Evidence(root) as snapshot:
        if spend_intent.replay(root, receipt, task=task, store=store, proof=snapshot) is not receipt:
            raise BlockedError("unverified author budget history")
        if proof is None and (run.get("review") or {}).get("method") == "model":
            # Standalone readers do not necessarily call verify_model_review.
            from review_execution import check_recorded_charge
            check_recorded_charge(root, task, store, snapshot)
        if (run.get("review") or {}).get("method") == "operator":
            from operator_review import prior_attempt
            prior_attempt(root, task, store, output, snapshot)
    return output


def ledger_write(db):
    # Serialize short ledger writes, never provider I/O.
    path = Path(db).resolve()
    return mr.lock(path.with_name(path.name + ".dispatch-write.lock"))


def apply_receipt(db, task, receipt, *, root, authorization_guard=None):
    with ledger_write(db):
        if receipt.get("state") != "completed":
            return _apply_receipt(db, task, receipt, root)
        generation = task["textExecution"].get("dispatchGeneration")
        with fence.commit(root, mr, cfg, generation, authorization_guard) as valid:
            if not valid or generation != receipt.get("dispatchGeneration"):
                # Retain the original receipt as evidence, never adopt a revoked result.
                receipt = {**receipt, "state": "authority_changed"}
            return _apply_receipt(db, task, receipt, root)


def _apply_receipt(db, task, receipt, root):
    """Retry only the same CAS write after unrelated ledger changes."""
    run = task["textExecution"]
    for attempt in range(3):
        try:
            fresh = ChannelTasks(db)
            checked = spend_intent.replay(root, receipt, task=task, store=fresh, adopting=True)
            return fresh.apply_text_receipt(task["id"], checked, expected_revision=task["revision"])
        except RevisionConflictError:
            # Recheck exact claim, original input and ancestry on every retry.
            if attempt == 2:
                break
        except ChannelTaskError:
            break
    return {"id": task["id"], "state": "stale_receipt", "invocation": run["invocation"], "receiptState": receipt.get("state")}


def authorized_images(root, contract):
    image_refs = contract.get("images", [])
    import mobile_images
    try:
        images, actual_image_refs = mobile_images.resolve(root, (contract or {}).get("imageScope"), [i["id"] for i in image_refs]) if image_refs else ((), [])
        if actual_image_refs != image_refs:
            raise ValueError("image metadata differs from authorized contract")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise BlockedError("authorized image content unavailable") from exc
    return images


def claim_evidence(store, root, current, expected_revision, seat, action, effort, allow_subscription, images):
    """Caller holds the child lock. This path can only inspect an existing invocation."""
    store._check_text_revision(current, expected_revision)
    store._text_guard(current, seat)
    try:
        receipt = recover_claim(root, current, store.text_input(current["id"]), seat=seat, action=action,
            effort=effort, allow_subscription=allow_subscription, scope=scope_of(root), resources=mr, images=images, store=store)
    except ValueError as exc:
        raise BlockedError(str(exc)) from exc
    if receipt.get("state") == "resource_waiting" and not retry_safe(
            receipt, current["textExecution"]["invocation"], seat):
        return {**receipt, "state": "needs_review"}
    return receipt


def check_goal_access(db, goal, guard, store=None, root=None):
    from channels import goal_origin
    goal_origin.require(db, goal)
    from organization_upgrade import require_access
    require_access(store, root, goal, guard)
    if "organizationPolicy" in goal and not getattr(guard, "organization_claim", False):
        raise BlockedError("organized goal requires active lease")
    if "intentMaterials" in goal:
        from intent_materials import require_current
        require_current(db, goal)
    if "delegationBinding" in goal:
        from delegated_goal import tick_allowed
        if not tick_allowed(db, goal, guard):
            raise BlockedError("live delegated enrollment required")


def run_task(db, root, task_id, *, seat, action, expected_revision, effort="min", allow_subscription=False, factory=mr.open_client, authorization_guard=None, worker=None, manual_repair_dispatch=False, wave=None):
    if not mr.org.permits(seat, action) or type(allow_subscription) is not bool:
        raise BlockedError("seat action not authorized")
    if type(manual_repair_dispatch) is not bool:
        raise BlockedError("explicit manual repair dispatch decision required")
    root = Path(root).resolve()
    with mr.lock(task_lock(db, task_id)), ExitStack() as claims:
        def inspect(store):
            current = store.get_task(task_id)
            manual_pending = current.get("manualRepairAwaitingDispatch", False)
            if type(manual_pending) is not bool:
                raise BlockedError("invalid manual repair dispatch state")
            if manual_pending and not manual_repair_dispatch:
                raise BlockedError("manual repair awaits an explicit owner advance")
            previous = current.get("textExecution")
            _goal = store.get_task(current["root"]) if current.get("goalStep") else None
            if _goal:
                check_goal_access(db, _goal["goalContract"], authorization_guard, store, root)
                step_history.require_plan(store, _goal["goalContract"])
            _contract = (_goal.get("goalContract") or {}).get("contract", {}) if _goal else {}
            ready = (current.get("goalStep") is not None and current["state"] in ("queued", "waiting")
                    and (previous is None or previous.get("status") == "resource_waiting"))
            if ready:
                from channels import goal_contract as gc
                # Preflight applies the same checks as a real claim.
                store._check_text_revision(current, expected_revision)
                store._text_guard(current, seat)
                blocker = gc.launch_blocker(store, current)
                if blocker:
                    raise BlockedError(blocker)
                from step_proof import dependencies
                dependencies(db, root, store, current)
                step = current["goalStep"]
                if (step["action"] != action or step["effort"] != effort or
                        allow_subscription != gc.allows_subscription(_contract)):
                    raise BlockedError("goal funding or step policy changed")
            if wave and not ready:
                raise BlockedError("planned task is no longer ready")
            return current, previous, _contract, ready

        if wave is not None:
            if wave.db != Path(db).resolve() or wave.root != root or wave.guard is not authorization_guard:
                raise BlockedError("worker wave changed")
            store = None
            inspected = wave.call("inspect", task_id, inspect)
        else:
            if authorization_guard is not None and authorization_guard() is not True:
                raise BlockedError("automatic enrollment changed")
            store = ChannelTasks(db)
            inspected = inspect(store)
        current, previous, _contract, ready = inspected
        if wave is not None:
            cancellation_requested = wave.cancellations.probe(task_id)
        images = authorized_images(root, _contract)
        if previous and previous.get("status") == "claimed":
            receipt = claim_evidence(store, root, current, expected_revision, seat, action, effort,
                                     allow_subscription, images)
            return apply_receipt(db, current, receipt, root=root, authorization_guard=authorization_guard)
        step_history.check(db, root, _contract, current)
        registry, index, config_revision, generation = (wave.resources if wave is not None
            else fence.snapshot(root, mr, cfg, authorization_guard))
        bindings = registry["seats"][seat]["bindings"]
        if worker is not None:
            if not current.get("goalStep") or worker[1] != config_revision:
                raise BlockedError("worker authorization changed")
            # The shared pool can only narrow the department's existing authority.
            bindings = [b for b in bindings if b in registry["agentPool"]["bindings"]]
            if len(worker) >= 3 and worker[2] is not None:
                # A planned worker may never spill into a sibling's reserved pool.
                bindings = [b for b in bindings if b == worker[2]]
            if not mr.goal_bindings(bindings, index, allow_subscription):
                return {**current, "dispatchPreflight": "no_department_pool_route"}
        spend_scope = (mr.spend_account.stages.task_allocation(mr.spend_account.scope(db, _contract), current)
                       if _contract else None)
        if ready:
            reason = mr.goal_quota_wait(root, index, bindings, allow_subscription, spend_scope)
            if reason is not None:
                # No new claim, invocation or artificial receipt. Keep the
                # authoritative task untouched; scheduler will revisit it.
                return {**current, "dispatchPreflight": reason}
        del store
        admission = worker[3] if worker and len(worker) == 4 else None
        if admission is not None:
            pool_path = root / "resource-pools" / (admission.pool + ".json")
            if len(bindings) != 1 or index[bindings[0]["sourceId"]]["quotaPool"] != admission.pool:
                raise BlockedError("planned pool changed")
            try:
                admission = claims.enter_context(pool_capacity.preclaim(pool_path, admission, group=wave.admissions if wave else None))
            except BlockingIOError:
                return {**current, "dispatchPreflight": "pool_reserved"}

        def claim(store, valid):
            if not valid:
                raise BlockedError("automatic enrollment changed")
            if admission is not None:
                if pool_capacity.cooling_until(pool_path) > time.time():
                    return {**current, "dispatchPreflight": "pool_unavailable"}, None
                if not spend_intent.current_policy(root, admission.revision):
                    return {**current, "dispatchPreflight": "configuration_changed"}, None
            if current.get("goalStep"):
                files = store.get_task(current["root"])["goalContract"]["contract"].get("contextFiles")
                if files:
                    from result_scope import require_scope
                    require_scope(files, seat, json.loads(store.text_input(task_id)))
            return store.begin_text(task_id, seat=seat, action=action, effort=effort,
                allow_subscription=allow_subscription, scope=scope_of(root), expected_revision=expected_revision,
                manual_repair_dispatch=manual_repair_dispatch, dispatch_generation=generation)

        if wave is not None:
            task, prompt = wave.call("claim", task_id, claim, generation)
        else:
            with ledger_write(db):
                store = ChannelTasks(db)
                for attempt in range(3):
                    try:
                        task, prompt = claim(store, fence.granted(authorization_guard))
                        break
                    except RevisionConflictError:
                        if attempt == 2:
                            raise
                        store = ChannelTasks(db)
                        store._check_text_revision(store.get_task(task_id), expected_revision)
            cancellation_requested = store.cancellation_check(task_id)
            del store
        if task.get("dispatchPreflight"):
            return task
        run = task["textExecution"]
        step_history.publish(db, _contract, task)

        def authorized():
            def matches(store):
                from step_proof import dependencies
                dependencies(db, root, store, task)
                return store.text_authorized(task_id, seat, run["invocation"], task["revision"], prompt)

            if wave is not None:
                return wave.call("authorize", task_id, matches, generation)
            return (fence.current(root, config_revision, generation, authorization_guard)
                    and matches(ChannelTasks(db))
                    and fence.matches(root, mr, cfg, generation, authorization_guard))

        receipt_path = root / "resource-receipts" / (run["invocation"] + ".json")
        if previous is not None and not receipt_path.exists():
            # Absence after a prior claim does not prove that no prompt was sent.
            receipt = {"invocation": run["invocation"], "seat": seat, "state": "missing_receipt"}
        else:
            if task.get("goalStep") is not None:
                bindings = mr.goal_bindings(bindings, index, allow_subscription)
            receipt = mr.run_bound(root, index, bindings, run["invocation"], prompt,
                seat=seat, action=action, effort=effort, allow_subscription=allow_subscription,
                factory=factory, before_prompt=authorized, cancel_check=cancellation_requested, dispatch_generation=generation,
                spend_scope=spend_scope,
                worker_id=worker[0] if worker else None, admission=admission,
                images=images, required=("text", "image") if images else ("text",))
        if wave is not None:
            return wave.receive(task, receipt)
        return apply_receipt(db, task, receipt, root=root, authorization_guard=authorization_guard)


def review_task(db, root, task_id, *, reviewer, output_digest, approved, evidence, expected_revision,
                authorization_guard=None):
    with mr.lock(task_lock(db, task_id)):
        if authorization_guard is not None and authorization_guard() is not True:
            raise BlockedError("goal enrollment changed")
        store = ChannelTasks(db)
        task = store.get_task(task_id)
        if task.get("goalStep"):
            goal = store.get_task(task["root"])["goalContract"]
            if "delegationBinding" in goal:
                raise BlockedError("delegated steps require model review")
            check_goal_access(db, goal, authorization_guard, store, root)
        author = task.get("textExecution", {}).get("seat")
        if not mr.org.permits(reviewer, "review", author_seat=author):
            raise BlockedError("reviewer is not an independent review seat")
        from operator_review import prior_attempt
        with spend_intent.Evidence(root) as proof:
            previous = prior_attempt(root, task, store, read_output(root, task, store, proof), proof)
        if authorization_guard is not None and authorization_guard() is not True:
            raise BlockedError("goal enrollment changed")
        return store.record_text_review(task_id, reviewer=reviewer, output_digest=output_digest,
            approved=approved, evidence=evidence, expected_revision=expected_revision, prior_digest=previous)


def finalize_reviewed(store, root, task_id, expected_revision, generation):
    """Verify both receipts at the point of local adoption under the grant."""
    import goal_review
    task = store.get_task(task_id)
    run = task["textExecution"]
    if ((run.get("review") or {}).get("method") != "model"
            or not generation or run["autoReview"].get("dispatchGeneration") != generation
            or goal_review.gc.launch_blocker(store, task, claiming=False)):
        raise BlockedError("review authority changed or expired before delivery")
    with spend_intent.Evidence(root) as proof:
        output = read_output(root, task, store, proof)
        goal_review.verify_model_review(store, Path(root), task, output, proof)
    return store.finalize_text(task_id, output, expected_revision=expected_revision)


def finalize_task(db, root, task_id, *, expected_revision, authorization_guard=None):
    with mr.lock(task_lock(db, task_id)):
        store = ChannelTasks(db)
        task = store.get_task(task_id)
        if task.get("goalStep"):
            check_goal_access(db, store.get_task(task["root"])["goalContract"], authorization_guard, store, root)
        run = task["textExecution"]
        if (run.get("review") or {}).get("method") == "model":
            generation = run["autoReview"].get("dispatchGeneration")
            with fence.commit(root, mr, cfg, generation, authorization_guard) as valid:
                if not valid:
                    raise BlockedError("review authority changed or expired before delivery")
                return finalize_reviewed(store, root, task_id, expected_revision, generation)
        if authorization_guard is not None and authorization_guard() is not True:
            raise BlockedError("automatic enrollment changed")
        return store.finalize_text(task_id, read_output(root, task, store), expected_revision=expected_revision)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", required=True, help="authoritative existing channel task ledger")
    p.add_argument("--data-dir", default=os.environ.get("CONSOLE_DATA_DIR", str(mr.ROOT / "data")))
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("run", "review", "finalize"):
        cmd = sub.add_parser(name)
        cmd.add_argument("task_id")
        cmd.add_argument("--expected-revision", type=int, required=True)
        if name == "run":
            cmd.add_argument("--seat", required=True)
            cmd.add_argument("--action", required=True)
            cmd.add_argument("--effort", default="min")
            cmd.add_argument("--allow-subscription", action="store_true")
        elif name == "review":
            cmd.add_argument("--reviewer", required=True)
            cmd.add_argument("--output-digest", required=True)
            cmd.add_argument("--decision", choices=("approve", "reject"), required=True)
            cmd.add_argument("--evidence", required=True)
    a = p.parse_args(argv)
    args = (a.db, a.data_dir, a.task_id)
    try:
        if a.command == "run":
            row = run_task(*args, seat=a.seat, action=a.action, expected_revision=a.expected_revision,
                           effort=a.effort, allow_subscription=a.allow_subscription)
        elif a.command == "review":
            row = review_task(*args, reviewer=a.reviewer, output_digest=a.output_digest,
                              approved=a.decision == "approve", evidence=a.evidence, expected_revision=a.expected_revision)
        else:
            row = finalize_task(*args, expected_revision=a.expected_revision)
    except (ChannelTaskError, OSError, ValueError) as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(row, ensure_ascii=False))
    return 1 if row["state"] == "stale_receipt" else 0


if __name__ == "__main__":
    sys.exit(main())
