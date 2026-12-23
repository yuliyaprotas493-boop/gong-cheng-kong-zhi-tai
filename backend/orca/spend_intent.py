"""Tie the configured budget to the last durable point before submission."""
import sqlite3

import spend_account as account


def current_policy(root, expected):
    if expected is None:
        return True
    try:
        if not account._active(root):
            return expected == 0
        with account._connection(root) as db:
            return account._balance(db)["revision"] == expected
    except (ValueError, sqlite3.Error, OSError):
        return False


def publish(root, path, rec, hold, expected, persist, *, scope=None):
    """Keep the price writer fenced only until the local crash marker is durable.

    No provider I/O in this transaction. A failure after persistence is
    ambiguous and must leave the reservation for reconciliation.
    """
    if hold is None:
        if expected not in (None, 0) or account._active(root):
            return False
        rec["state"] = "in_flight"
        persist(path, rec)
        return True
    with account._connection(root, write=True) as db:
        row = account._balance(db)
        revision = row["revision"]
        if (revision != hold["revision"] or expected not in (None, revision)
                or row["cap"] < row["held"] + row["spent"] or not account.reconciled(db, row)):
            return False
        pending = db.execute(
            "SELECT * FROM charges WHERE invocation=? AND fingerprint=? AND revision=? "
            "AND reserved=? AND actual IS NULL",
            (rec["invocation"], rec["fingerprint"], revision, hold["reservedMicros"])).fetchone()
        if not pending:
            raise account.BudgetError("reservation unavailable")
        key, stage, step = account.stages.parts(scope)
        if account.limits.detailed(db) and (pending["stage"], pending["step"]) != (stage, step):
            return False
        if (pending["scope"] != key or hold["unit"] != row["unit"]
                or account.limits.remaining(db, scope, row["cap"] - row["held"] - row["spent"],
                                            publishing=True) < 0):
            return False
        if account.limits.enabled(db):
            if pending["published"] != 0:
                raise account.BudgetError("already published")
            db.execute("UPDATE charges SET published=1 WHERE invocation=?", (rec["invocation"],))
            account.history.publish(db, rec["invocation"])
        rec["budget"] = hold
        rec["state"] = "in_flight"
        persist(path, rec)
        return True


def _current(root, path, rec, hold, scope, binding, source):
    """Read the committed reservation after publication and the last authorization check.

    A restored database can have the same identity, revision and prices but
    predate this invocation. No DB locks are kept around network operations.
    """
    import json
    try:
        if rec["state"] != "in_flight" or json.loads(path.read_bytes()) != rec:
            return False
        if hold is None:
            return "budget" not in rec and not account._active(root)
        if rec["budget"] != hold:
            return False
        with account._connection(root) as db:
            row = account._balance(db)
            available = row["cap"] - row["spent"] - row["held"]
            if (row["unit"] != hold["unit"] or row["revision"] != hold["revision"]
                    or not account.reconciled(db, row) or available < 0):
                return False
            route, price = account._price(db, binding, source)
            charge = db.execute("SELECT * FROM charges WHERE invocation=? AND actual IS NULL",
                                (rec["invocation"],)).fetchone()
            key, stage, step = account.stages.parts(scope)
            if (not charge or charge["scope"] != key or charge["fingerprint"] != rec["fingerprint"]
                    or charge["revision"] != row["revision"] or charge["route"] != route
                    or price != charge["reserved"] or price != hold["reservedMicros"]
                    or account.limits.enabled(db) and charge["published"] != 1
                    or account.limits.detailed(db) and (charge["stage"], charge["step"]) != (stage, step)):
                return False
            return account.limits.remaining(db, scope, available, publishing=True) >= 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def require_current(root, path, rec, hold, scope, binding, source, blocker):
    reason = blocker()
    if reason or not _current(root, path, rec, hold, scope, binding, source):
        rec["recoveryReason"] = reason or "publication_changed"
        raise account.BudgetError("publication changed")


def replay(root, record, scope):
    """A cached response is never authority to recreate a missing reservation."""
    if record.get("state") != "completed" or "budget" not in record:
        return record
    try:
        with account._connection(root) as db:
            balance = account._balance(db)
            charge = db.execute("SELECT * FROM charges WHERE invocation=?", (record["invocation"],)).fetchone()
            key, stage, step = account.stages.parts(scope)
            if (charge and account.reconciled(db, balance) and charge["scope"] == key
                    and charge["fingerprint"] == record["fingerprint"]
                    and (not account.limits.enabled(db) or charge["published"] == 1)
                    and (not account.limits.detailed(db) or (charge["stage"], charge["step"]) == (stage, step))
                    and record["budget"] == dict(unit=balance["unit"], revision=charge["revision"],
                                                 reservedMicros=charge["reserved"])):
                return record
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        pass
    return dict(record, state="needs_review", recoveryReason="unverified_budget_history", output="")
