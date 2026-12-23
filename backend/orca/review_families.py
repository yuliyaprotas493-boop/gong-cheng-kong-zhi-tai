"""Use the host's exact delegation attestations, never a model-supplied family."""
import json
from pathlib import Path

from channel_tasks import BlockedError
from channels import goal_contract as gc

_FIELDS = ("sourceId", "platform", "model")


def independent(families, author, reviewer):
    from delivery_evidence import _family
    try:
        return (author["model"].strip().casefold() != reviewer["model"].strip().casefold()
                and _family(families, author) != _family(families, reviewer))
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def current(db, root):
    if "delegationBinding" not in root["goalContract"]:
        return None
    from delegated_goal import require_enrollment
    _, row = require_enrollment(db, root)
    return {tuple(item[:3]): item[3] for item in row["delegation"]["families"]}


def route_key(families, author):
    """Hashable for both schedulers. Empty set means no delegated reviewer."""
    if families is None:
        return author["model"]
    return frozenset(key for key in families if independent(families, author, dict(zip(_FIELDS, key))))


def allowed(key, binding):
    if isinstance(key, frozenset):
        return tuple(binding[k] for k in _FIELDS) in key
    return binding["model"].strip().casefold() != key.strip().casefold()


def verify(store, root, task, directory, receipt, author, actual):
    """Recheck the persisted identities under the enrollment commit fence."""
    families = current(store.path, root)
    if families is None:
        return False
    run = task["textExecution"]
    if not independent(families, author, actual):
        raise BlockedError("independent delegated reviewer required")
    path = Path(directory) / "resource-receipts" / (run["autoReview"]["invocation"] + ".json")
    if gc.digest(json.loads(path.read_text())) != gc.digest(receipt):
        raise BlockedError("delegated review receipt changed")
    return True
