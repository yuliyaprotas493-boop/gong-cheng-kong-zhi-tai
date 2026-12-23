"""Simulate a delegated author and independent review against one account snapshot."""
from pathlib import Path
import sqlite3

import council_budget
import goal_review
import review_families
import spend_account as account
from channels import goal_contract as gc


def fundable(config, row, goal, task, *, resources=None):
    """An advisory check. Both calls still require ordinary transactional holds."""
    directory = Path(config["dataDir"])
    contract = goal["contract"]
    scope = account.scope(config["db"], contract)
    key = task["goalStep"]["key"]
    families = row["delegation"]["families"]
    subscription = gc.allows_subscription(contract)
    try:
        if resources is None:
            _, registry, index = goal_review.cfg.read_locked(directory, goal_review.mr)
        else:
            registry, index = resources
        with account._connection(directory) as db:
            account.history.require(db, account._balance(db))
            trial = council_budget._Trial(db, scope, registry, index, subscription, families)
            return _fits(trial, key, task["owner"], registry, index, subscription,
                         {tuple(item[:3]): item[3] for item in families})
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
        return False


def _fits(trial, key, seat, registry, index, subscription, families):
    repair = account.stages.Allocation(trial.scope, "repair", key)
    bindings = registry["seats"][seat]["bindings"]
    # Repair authorization still covers every affordable fallback route.
    eligible = goal_review.mr.goal_bindings(bindings, index, subscription)
    checks = [ok for _, ok in pairs(trial, repair, eligible, registry, index, subscription, families)]
    return bool(checks) and all(checks)


def pairs(trial, allocation, bindings, registry, index, subscription, families):
    """Test each binding against the same starting balance, including group limits."""
    db = trial.db
    review = account.stages.Allocation(trial.scope, "review", allocation.step)
    db.execute("DELETE FROM trial")
    available = account.limits.remaining(db, allocation, trial.available)
    for author in bindings:
        if goal_review.cfg.binding_problem(author, index):
            continue
        source = index[author["sourceId"]]
        cost = account._price(db, author, source)[1]
        if cost is None or cost > available or "text" not in source["models"][author["model"]]["capabilities"]:
            continue
        db.execute("DELETE FROM trial")
        db.execute("INSERT INTO trial VALUES(?,?,?,?,NULL)", (trial.scope, allocation.stage, allocation.step, cost))
        left = account.limits.remaining(db, review, trial.available - cost)
        allowed = review_families.route_key(families, author)
        reviewers = goal_review.routes(registry, index, "menxia.1", allowed, allow_subscription=subscription)
        for reviewer in reviewers:
            source = index[reviewer["sourceId"]]
            fee = account._price(db, reviewer, source)[1]
            if fee is not None and fee <= left and "text" in source["models"][reviewer["model"]]["capabilities"]:
                yield author, True
                break
        else:
            yield author, False
