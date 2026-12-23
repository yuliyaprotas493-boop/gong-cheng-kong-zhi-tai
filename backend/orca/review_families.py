"""Use the host's exact delegation attestations, never a model-supplied family."""
import json
import sqlite3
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


def authors(goal, registry, index, seat, subscription, task):
    """Prune unusable author alternatives before either scheduler picks a pool.

    A lone route or a currently unconfigured reviewer retains the normal
    review wait path. Authorization and actual identities are checked again
    by the dispatch fence and review commit.
    """
    bindings = registry["seats"][seat]["bindings"]
    bound = goal.get("delegationBinding")
    if not bound or len(bindings) < 2 or not registry["seats"]["menxia.1"]["bindings"]:
        return bindings
    from delegated_goal import binding
    from goal_wakeup import read_config
    import goal_review
    path = bound["config"]
    config = read_config(path)
    rule = next((r["delegation"] for r in config["goals"] if "delegation" in r
                 and binding(r["delegation"], path) == bound), None)
    if rule is None:
        raise BlockedError("delegation changed")
    families = {tuple(item[:3]): item[3] for item in rule["families"]}
    available = goal_review.mr.goal_bindings(bindings, index, subscription)
    import council_budget
    import repair_budget
    import spend_account as account
    scope = account.scope(config["db"], goal["contract"])
    allocation = account.stages.task_allocation(scope, task)
    try:
        with account._connection(config["dataDir"]) as db:
            account.history.require(db, account._balance(db))
            trial = council_budget._Trial(db, scope, registry, index, subscription, rule["families"])
            return [b for b, ok in repair_budget.pairs(trial, allocation, available, registry, index,
                                                       subscription, families) if ok]
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
        return []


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
