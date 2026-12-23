"""A human review never turns an earlier model call into an approval or erases its cost."""
import hashlib
from pathlib import Path
import sqlite3

from channel_tasks import BlockedError
from channels.goal_contract import allows_subscription, digest


def prior_attempt(root, task, store, output, proof):
    run = task["textExecution"]
    review = run.get("review") or {}
    if "autoReview" not in run and "priorReviewDigest" not in review:
        return None
    try:
        return _verified(Path(root), task, store, output, proof, run, review)
    except (TypeError, ValueError, KeyError, OSError, AttributeError, RecursionError, sqlite3.Error):
        raise BlockedError("prior review receipt or cost requires reconciliation") from None


def _verified(root, task, store, output, proof, run, review):
    from accepted_cost import _receipt
    from receipt_recovery import retry_safe
    import review_execution as execution
    marker = run["autoReview"]
    goal = store.get_task(task["root"])["goalContract"]
    contract = goal["contract"]
    prompt = execution.prompt_for(store.text_input(task["id"]), output, run,
                                  contract_files=contract.get("contextFiles"))
    rec = _receipt(root, marker["invocation"])
    stamp = digest(rec)
    if ("delegationBinding" in goal or "modelEvidence" in review
            or marker.get("scope") != execution.tt.scope_of(root)
            or marker["authorInvocation"] != run["invocation"] or marker["outputDigest"] != run["outputDigest"]
            or marker["promptDigest"] != hashlib.sha256(prompt.encode()).hexdigest()
            or marker["invocation"] == run["invocation"] or rec["seat"] != marker["reviewer"]
            or rec["action"] != marker["action"]
            or rec["fingerprint"] != execution.fingerprint(marker, run["seat"], prompt, allows_subscription(contract))
            or marker.get("fallbackDigest", stamp) != stamp
            or review.get("priorReviewDigest", stamp) != stamp):
        raise ValueError
    if marker["status"] == "invalid_review" and rec["state"] == "completed":
        if rec.get("dispatchGeneration") != marker["dispatchGeneration"]:
            raise ValueError
        if "fallbackDigest" not in marker:
            # Old records did not pin failed attempts. Only a verifiably
            # malformed report is eligible, never a valid rejection or approval.
            try:
                execution.review._decision_python(rec["output"])
            except ValueError:
                pass
            else:
                raise ValueError
    elif (marker["status"] != "resource_waiting" or "budget" in rec
          or not retry_safe(rec, marker["invocation"], marker["reviewer"])):
        raise ValueError
    if not proof.matches(rec, task=task, store=store, review=True):
        raise ValueError
    return stamp
