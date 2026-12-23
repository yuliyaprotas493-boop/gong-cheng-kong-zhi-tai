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
        rec["budget"] = hold
        rec["state"] = "in_flight"
        persist(path, rec)
        return True
