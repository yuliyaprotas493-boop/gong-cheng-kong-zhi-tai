"""Tie the configured budget to the last durable point before submission."""
from contextlib import ExitStack
from pathlib import Path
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


class Evidence(ExitStack):
    """One read-only account snapshot per local proof, never across provider I/O."""

    def __init__(self, root):
        super().__init__()
        self.root = Path(root).resolve()
        self.db = None
        self.detailed = {}
        self.balance = None

    def require_root(self, root):
        if Path(root).resolve() != self.root:
            raise account.BudgetError("account proof belongs to another workspace")

    def connection(self, root):
        self.require_root(root)
        if self.db is None:
            self.db = self.enter_context(account._connection(self.root))
        return self.db

    def matches(self, record, scope=None, *, task=None, store=None, review=False):
        if self.db is None and not account._active(self.root):
            return "budget" not in record
        if self.db is None:
            self.connection(self.root)
        raw = self.db.execute("SELECT * FROM charges WHERE invocation=?", (record["invocation"],)).fetchone()
        if "budget" not in record:
            # A call before budget activation has neither a charge nor an
            # event. Removing the budget field from a funded reply cannot
            # downgrade it, including after restoring only the account file.
            return raw is None and not self.db.execute(
                "SELECT 1 FROM witness.events WHERE invocation=?", (record["invocation"],)).fetchone()
        if not raw:
            return False
        if self.balance is None:
            balance = account._balance(self.db)
            account.history.require(self.db, balance)
            self.balance = balance
        from accepted_cost import _attributed, _detailed_scopes, _funding, _settlement_valid
        charge = dict(raw)
        if task and task.get("goalStep"):
            # A standalone output reader only has the stored charge and the
            # step. Every adoption/signature also supplies the original ledger.
            key = charge["scope"]
            if store is not None:
                goal = store._task_ref(task["root"])["goalContract"]
                key = account.scope(getattr(store, "path", None), goal["contract"])
            if not key:
                return False
            scope = account.stages.task_allocation(key, task, review=review)
        key, stage, step = account.stages.parts(scope)
        if charge["scope"] != key or charge["revision"] > self.balance["revision"]:
            return False
        # v1 rows retain NULL after ALTER TABLE. The v2 insert trigger
        # forbids new NULLs and the witness covers the original value.
        if charge.get("published") not in (None, 1):
            return False
        if key not in self.detailed:
            self.detailed[key] = _detailed_scopes(self.db, (key,))
        return (_attributed(charge, stage, step, self.detailed[key])
                and _settlement_valid(charge) and bool(_funding(record, charge, self.balance["unit"])))


def replay(root, record, scope=None, *, task=None, store=None, review=False, proof=None, adopting=False):
    """A cached response is never authority to recreate a missing reservation."""
    if record.get("state") != "completed":
        return record
    try:
        with ExitStack() as local:
            snapshot = proof or local.enter_context(Evidence(root))
            snapshot.require_root(root)
            if not snapshot.matches(record, scope, task=task, store=store, review=review):
                raise account.BudgetError("unverified budget history")
            if adopting:
                from accepted_cost import _receipt, digest
                from step_history import verify_store
                verify_store(store, root, task, snapshot)
                if digest(_receipt(Path(root), record["invocation"])) != digest(record):
                    raise account.BudgetError("receipt changed before adoption")
            return record
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, RecursionError, AttributeError):
        pass
    return dict(record, state="needs_review", recoveryReason="unverified_budget_history", output="")
