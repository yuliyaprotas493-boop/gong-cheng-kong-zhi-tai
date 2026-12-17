"""Recover a claimed text invocation without launching or charging another call."""
import hashlib
import json
from pathlib import Path


def recover_claim(root, task, prompt, *, seat, action, effort, allow_subscription, scope, resources, images=()):
    """Caller holds task lock. Receipt lock also fences direct resource callers.

    A completed or uncertain receipt is only evidence, never fresh permission.
    No resource configuration read or remote process is needed.
    """
    run = task.get("textExecution") or {}
    identity = {"seat": seat, "action": action, "effort": effort,
                "allowSubscription": allow_subscription, "scope": scope,
                "inputDigest": hashlib.sha256(prompt.encode()).hexdigest()}
    if (task.get("state") != "running" or task.get("owner") != seat
            or run.get("status") != "claimed" or run.get("claimRevision") != task.get("revision")
            or any(run.get(k) != v for k, v in identity.items())
            or not resources.identifier(run.get("invocation"))):
        raise ValueError("claim identity changed; reconcile before recovering")
    invocation = run["invocation"]
    path = Path(root) / "resource-receipts" / (invocation + ".json")
    requirements = ["text", "image"] if images else ["text"]
    inputs = [seat, action, None, prompt, sorted(requirements), effort, allow_subscription]
    if images: inputs.append({"images": [image.fingerprint() for image in images]})
    fingerprint = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    fallback = {"invocation": invocation, "seat": seat, "state": "needs_review"}
    with resources.lock(path.with_suffix(".lock")):
        try:
            receipt = json.loads(path.read_text())
        except FileNotFoundError:
            return {**fallback, "state": "missing_receipt"}
        except (OSError, ValueError):
            return fallback
        if (not isinstance(receipt, dict) or receipt.get("invocation") != invocation
                or receipt.get("seat") != seat or receipt.get("fingerprint") != fingerprint):
            return fallback
        if receipt.get("state") in ("completed", "resource_waiting"):
            return receipt
        return fallback
