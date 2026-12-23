"""Trusted-host fixtures only. Every exchange command runs in a fresh interpreter."""
import json
from pathlib import Path
import re


def check_exchange(grant, run, invoke, calls, advice, require):
    import handoff_target
    import model_resources as mr
    import spend_account as account

    source, target = Path(grant.source.environment), Path(grant.target.environment)
    invocation, _ = handoff_target.scope(grant)
    for endpoint in (grant.source, grant.target):
        mr.atomic_json(Path(endpoint.environment) / "handoff-identity.json",
                       dict(version=1, owner=endpoint.owner, project=endpoint.project, ledger=endpoint.ledger, epoch=1))

    def artifact(root, suffix):
        return root / f"{invocation}.{suffix}.json"

    offer, permit = artifact(source, "offer"), artifact(target, "permit")
    released, accepted = artifact(target, "released"), artifact(source, "accepted")

    def blocked_send():
        invoke("request", denied=True)
        require(not calls and not account.status(target)["heldMicros"], "unverified_release")

    # Supplying the grant is insufficient. Independently remove each approval.
    mr.atomic_json(offer, invoke("offer")["approval"])
    consent = invoke("permit")["approval"]
    require(not permit.exists(), "implicit_permit")
    blocked_send()
    mr.atomic_json(permit, consent)
    saved_offer = offer.with_suffix(".held")
    offer.rename(saved_offer)
    try:
        blocked_send()
    finally:
        saved_offer.rename(offer)
    changed = 0
    for marker in (run, run["autoReview"]):
        path = source / "resource-receipts" / (marker["invocation"] + ".json")
        saved = path.read_bytes()
        try:
            mr.atomic_json(path, dict(json.loads(saved), output="changed"))
            blocked_send()
            changed += 1
        finally:
            path.write_bytes(saved)

    first = invoke("request")
    receipt = first["receipt"]
    require(isinstance(receipt, str) and re.fullmatch("[a-f0-9]{64}", receipt), "receipt_hash")
    budget = account.status(target)
    require(len(calls) == 1 and budget["heldMicros"] == 10, "single_request")

    def checkpoint(result, state):
        expected = dict(state=state, receipt=receipt)
        require(result == expected and invoke("status") == expected, "handoff_" + state)
        require(invoke("request") == expected and len(calls) == 1, "replay_sent")
        require(account.status(target) == budget, "replay_cost")
        return state

    def review(side):
        result = invoke(side + "-review")
        require(result["advice"] == advice and result["receipt"] == receipt, "wrong_review")
        return result["approval"]

    states = [checkpoint(first, "target_review_required")]
    invoke("source-review", denied=True)
    invoke("accept", denied=True)
    publish = review("target")
    invoke("release", denied=True)
    require(not released.exists() and not accepted.exists(), "implicit_release")
    mr.atomic_json(artifact(target, "release"), publish)
    states.append(checkpoint(invoke("release"), "source_review_required"))
    require(released.stat().st_mode & 0o777 == 0o600 and not accepted.exists(), "release_record")
    adoption = review("source")
    invoke("accept", denied=True)
    require(not accepted.exists(), "implicit_acceptance")
    mr.atomic_json(artifact(source, "accept"), adoption)

    # Recheck authorization even when the source already prepared its signature.
    try:
        mr.atomic_json(permit, dict(consent, invalid=True))
        invoke("source-review", denied=True)
        invoke("accept", denied=True)
        require(not accepted.exists(), "stale_acceptance")
    finally:
        mr.atomic_json(permit, consent)
    states.append(checkpoint(invoke("accept"), "advice_accepted"))
    require(accepted.stat().st_mode & 0o777 == 0o600 and released.is_file()
            and not artifact(target, "accepted").exists() and not artifact(source, "released").exists(),
            "separate_records")
    return dict(states=states, deniedChanges=changed, independentApprovals=True, withheldBeforeRelease=True,
                separateRecords=True, blockedStalePermit=True, explicitAcceptance=True)
