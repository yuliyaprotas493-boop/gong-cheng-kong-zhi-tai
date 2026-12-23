"""Durable, single-currency budget per data directory.

The channel ledger owns task state. This SQLite file owns only price ceilings,
reservations and operator-confirmed charges. No callback can release a hold.
"""
from contextlib import closing, contextmanager
import hashlib
import json
import os
import secrets
from durable_files import sync_directory, lock
from pathlib import Path
import re
import sqlite3
import stat
import time

import spend_limits as limits
import spend_history as history
import spend_stages as stages
from spend_limits import BudgetError, MAX_AMOUNT, amount as _amount

ACCOUNT = "spend-account"
MARKER = ".spend-enabled"
SCHEMA = """
CREATE TABLE balance(
    id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT NOT NULL, unit TEXT NOT NULL, revision INTEGER NOT NULL,
    cap INTEGER NOT NULL CHECK(cap>=0), held INTEGER NOT NULL CHECK(held>=0),
    spent INTEGER NOT NULL CHECK(spent>=0)
) STRICT;
CREATE TABLE prices(
    route TEXT PRIMARY KEY, amount INTEGER NOT NULL CHECK(amount>0)
) STRICT;
CREATE TABLE charges(
    invocation TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, route TEXT NOT NULL, scope TEXT,
    revision INTEGER NOT NULL, reserved INTEGER NOT NULL CHECK(reserved>0),
    created INTEGER NOT NULL, actual INTEGER CHECK(actual>=0), evidence TEXT UNIQUE,
    settled INTEGER,
    CHECK ((actual IS NULL) = (evidence IS NULL) AND (actual IS NULL) = (settled IS NULL))
) STRICT;
CREATE INDEX scope ON charges(scope);
CREATE INDEX pending ON charges(created, invocation) WHERE actual IS NULL;
PRAGMA user_version=1;
"""


def _route(source, model, funding):
    if (not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", source)
            or not isinstance(model, str) or not model.strip() or len(model) > 512
            or funding not in ("free", "subscription")):
        raise BudgetError("invalid or unauthorized budget route")
    return hashlib.sha256(json.dumps([source, model, funding]).encode()).hexdigest()


def _policy(raw):
    if (not isinstance(raw, dict) or set(raw) - {"scopeLimits"} != {"unit", "capMicros", "routes"}
            or raw["unit"] not in ("CNY", "USD", "CREDIT")
            or not isinstance(raw["routes"], list) or not 1 <= len(raw["routes"]) <= 4096):
        raise BudgetError("bad budget policy")
    prices = {}
    for item in raw["routes"]:
        if not isinstance(item, dict) or set(item) != {"sourceId", "model", "funding", "reserveMicros"}:
            raise BudgetError("bad route price")
        key = _route(item["sourceId"], item["model"], item["funding"])
        if key in prices or not _amount(item["reserveMicros"]):
            raise BudgetError("duplicate or unpriced route")
        prices[key] = item["reserveMicros"]
    return raw["unit"], _amount(raw["capMicros"]), prices, (
        limits.parse(raw["scopeLimits"]) if "scopeLimits" in raw else None)


def _identity(root):
    return history.identity(root, MARKER, ACCOUNT)


def _active(root):
    if _identity(root) is None:
        return False
    if not stat.S_ISDIR((Path(root) / ACCOUNT).lstat().st_mode):
        raise BudgetError("budget directory unavailable")
    return True


@contextmanager
def _connection(root, *, write=False, create=False):
    directory = Path(root).resolve() / ACCOUNT
    path = directory / "account.sqlite3"
    if create:
        identity = secrets.token_hex(16)
        with (directory.parent / MARKER).open("x", encoding="ascii") as marker:
            marker.write(history.PREFIX + identity)
            marker.flush()
            os.fsync(marker.fileno())
        sync_directory(directory.parent)
        directory.mkdir(mode=0o700)
        sync_directory(directory.parent)
    elif not _active(root) or not stat.S_ISREG(path.lstat().st_mode):
        raise BudgetError("budget file unavailable")
    mode = "rwc" if create else "rw" if write else "ro"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=2,
                                 isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        if create:
            db.executescript(SCHEMA)
            sync_directory(directory)
        history.attach(db, directory, MARKER, mode)
        # On exceptions close() rolls back all changes, including a failed COMMIT.
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] not in (1, 2, 3):
            raise BudgetError("unsupported budget schema")
        if not create and _balance(db)["identity"] != _identity(root):
            raise BudgetError("budget identity changed")
        if create:
            history.create(db)
        yield db
        db.commit()


def _balance(db):
    row = db.execute("SELECT * FROM balance WHERE id=1").fetchone()
    if row is None or row["revision"] < 1 or row["unit"] not in ("CNY", "USD", "CREDIT"):
        raise BudgetError("budget account unavailable")
    return row


def reconciled(db, row):
    """Do not treat a partial restore as fresh capacity or proof of a hold."""
    return history.matches(db, row)


def _summary(row):
    left = row["cap"] - row["held"] - row["spent"]
    return {"enabled": True, "unit": row["unit"], "revision": row["revision"],
            "capMicros": row["cap"], "heldMicros": row["held"], "spentMicros": row["spent"],
            "availableMicros": max(0, left), "overrunMicros": max(0, -left)}


def configure(root, policy, *, expected_revision):
    unit, cap, prices, scoped = _policy(policy)
    if type(expected_revision) is not int or expected_revision < 0:
        raise BudgetError("invalid expected revision")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    create = not _active(root)
    if create != (expected_revision == 0):
        raise BudgetError("budget revision changed")
    with _connection(root, write=True, create=create) as db:
        if create:
            db.execute("INSERT INTO balance VALUES(1,?,?,1,?,0,0)", (_identity(root), unit, cap))
        else:
            row = _balance(db)
            history.require(db, row)
            if row["unit"] != unit or row["revision"] != expected_revision:
                raise BudgetError("budget revision or accounting unit changed")
            db.execute("UPDATE balance SET cap=?, revision=revision+1 WHERE id=1", (cap,))
            db.execute("DELETE FROM prices")
        limits.install(db, scoped)
        db.executemany("INSERT INTO prices VALUES(?,?)", prices.items())
        history.policy(db)
        return _summary(_balance(db))


def status(root, *, pending=0):
    if type(pending) is not int or not 0 <= pending <= 100:
        raise BudgetError("invalid pending limit")
    if not _active(root):
        return {"enabled": False}
    with _connection(root) as db:
        row = _balance(db)
        result = _summary(row)
        if not reconciled(db, row):
            result.update(availableMicros=0, reconciliationRequired=True)
        if pending:
            result["pending"] = [dict(r) for r in db.execute(
                "SELECT invocation,created,reserved AS reservedMicros,revision FROM charges "
                "WHERE actual IS NULL ORDER BY created,invocation LIMIT ?", (pending,))]
        return result


def _transition(row, reserved, actual=None):
    # Integer strings cross the common JSON ABI unchanged beyond 2**53.
    import organization as org
    batch = org.core_decisions.batch
    if batch is None:
        raise BudgetError("budget core unavailable")
    facts = {name: str(row[name]) for name in ("cap", "held", "spent")}
    facts.update(op="reserve" if actual is None else "settle", reserved=str(reserved))
    if actual is not None:
        facts["actual"] = str(actual)
    try:
        [result] = batch.run_batch(org._console_core_bin(), [("spend", facts)], {"spend"}, (), 2)
    except batch.BatchUnavailable as exc:
        raise BudgetError("budget core unavailable") from exc
    value = result.get("value")
    if result.get("status") != "ok" or not isinstance(value, dict) or type(value.get("accepted")) is not bool:
        raise BudgetError("invalid budget decision")
    if not value["accepted"]:
        if actual is not None:
            raise BudgetError("unrecorded settlement")
        return None
    held = row["held"] + reserved if actual is None else row["held"] - reserved
    spent = row["spent"] + (actual or 0)
    left = row["cap"] - held - spent
    # A corrupt or wrong-generation core may never mint credit.
    if (held < 0 or (actual is None and left < 0) or
            value != {"accepted": True, "held": str(held), "spent": str(spent),
                      "available": str(max(left, 0)), "overrun": str(max(-left, 0))}):
        raise BudgetError("inconsistent budget decision")
    return held, spent


def settle(root, invocation, actual, evidence):
    """Caller supplies the unique digest of an independently verified invoice line."""
    _amount(actual)
    if (not isinstance(evidence, str) or not re.fullmatch("[0-9a-f]{64}", evidence)
            or not isinstance(invocation, str) or not re.fullmatch("[A-Za-z0-9_.-]{1,100}", invocation)):
        raise BudgetError("invalid settlement evidence")
    # Never release a live prompt's reservation. A crashed sender releases this lock.
    path = Path(root) / "resource-receipts" / (invocation + ".lock")
    with lock(path, nonblocking=True), _connection(root, write=True) as db:
        row = _balance(db)
        history.require(db, row)
        charge = db.execute("SELECT * FROM charges WHERE invocation=?", (invocation,)).fetchone()
        if not charge:
            raise BudgetError("unknown reservation")
        if charge["actual"] is not None:
            if (actual, evidence) != (charge["actual"], charge["evidence"]):
                raise BudgetError("conflicting settlement")
            return _summary(row)
        held, spent = _transition(row, charge["reserved"], actual)
        try:
            db.execute("UPDATE charges SET actual=?, evidence=?, settled=? WHERE invocation=?",
                       (actual, evidence, int(time.time()), invocation))
        except sqlite3.IntegrityError as exc:
            raise BudgetError("invoice line already used") from exc
        history.settle(db, invocation)
        db.execute("UPDATE balance SET held=?, spent=? WHERE id=1", (held, spent))
        return _summary(_balance(db))


def _price(db, binding, source):
    route = _route(binding["sourceId"], binding["model"], source["funding"])
    price = db.execute("SELECT amount FROM prices WHERE route=?", (route,)).fetchone()
    return route, price[0] if price else None


def candidates(root, bindings, index, invocation=None, scope=None):
    """Advisory only. Prevent claiming work or opening clients solely to wait."""
    try:
        if not _active(root):
            return bindings, None
        with _connection(root) as db:
            if invocation and db.execute("SELECT 1 FROM charges WHERE invocation=?", (invocation,)).fetchone():
                return [], "reservation_exists"
            row = _balance(db)
            if not reconciled(db, row):
                return [], "budget_unavailable"
            left = limits.remaining(db, scope, row["cap"] - row["held"] - row["spent"])
            allowed, mapped = [], False
            for binding in bindings:
                source = index.get(binding["sourceId"])
                if not source or source["funding"] not in ("free", "subscription"):
                    continue
                _, price = _price(db, binding, source)
                if price is not None:
                    mapped = True
                    if price <= left:
                        allowed.append(binding)
            return allowed, None if allowed else ("budget_exhausted" if mapped else "budget_unpriced")
    except (ValueError, sqlite3.Error, OSError, KeyError, TypeError):
        return [], "budget_unavailable"


def reserve(root, binding, source, invocation, fingerprint, scope=None):
    """Last gate under the receipt lock. Never hold a DB lock across provider I/O."""
    try:
        if not _active(root):
            return None, None
        with _connection(root, write=True) as db:
            if db.execute("SELECT 1 FROM charges WHERE invocation=?", (invocation,)).fetchone():
                return None, "reservation_exists"
            row = _balance(db)
            if not reconciled(db, row):
                return None, "budget_unavailable"
            route, price = _price(db, binding, source)
            if price is None:
                return None, "budget_unpriced"
            if price > limits.remaining(db, scope, row["cap"] - row["held"] - row["spent"]):
                return None, "budget_exhausted"
            transition = _transition(row, price)
            if transition is None:
                return None, "budget_exhausted"
            key, stage, step = stages.parts(scope)
            fields = dict(invocation=invocation, fingerprint=fingerprint, route=route, revision=row["revision"],
                          reserved=price, created=int(time.time()), scope=key)
            if limits.detailed(db):
                fields.update(stage=stage, step=step)
            if limits.enabled(db):
                fields["published"] = 0
            db.execute(f"INSERT INTO charges({','.join(fields)}) VALUES({','.join('?' * len(fields))})",
                       tuple(fields.values()))
            history.reserve(db, invocation)
            db.execute("UPDATE balance SET held=?, spent=? WHERE id=1", transition)
            return {"revision": row["revision"], "unit": row["unit"], "reservedMicros": price}, None
    except (ValueError, sqlite3.Error, OSError, KeyError, TypeError, OverflowError):
        return None, "budget_unavailable"

def withdraw_unsent(root, invocation, fingerprint):
    """Only the holder of the receipt lock may abort before its send fence.

    A crash or an ambiguous disk operation leaves the hold for reconciliation.
    No sent, in-flight or operator-settled reservation can be released here.
    """
    path = Path(root) / "resource-receipts" / (invocation + ".json")
    with _connection(root, write=True) as db:
        rec = json.loads(path.read_text())
        if (rec.get("state") != "resource_waiting" or rec.get("invocation") != invocation
                or rec.get("fingerprint") != fingerprint):
            raise BudgetError("unverified withdrawal")
        history.require(db, _balance(db))
        unsent = "AND published=0 " if limits.enabled(db) else ""
        found = db.execute("DELETE FROM charges WHERE invocation=? AND fingerprint=? "
                           f"AND actual IS NULL {unsent}RETURNING reserved", (invocation, fingerprint)).fetchone()
        if not found:
            raise BudgetError("missing unsubmitted reservation")
        history.withdraw(db, invocation)
        db.execute("UPDATE balance SET held=held-? WHERE id=1", (found[0],))


class PriceSnapshot:
    """A read-only scheduling hint. Only reserve() can authorize a hold."""

    def __init__(self, db, scope, allocations):
        row = _balance(db)
        self.revision = row["revision"]
        left = row["cap"] - row["held"] - row["spent"]
        self.available = max(0, limits.remaining(db, scope, left, aggregate=bool(allocations)))
        self.per_step = {}
        if allocations and limits.detailed(db):
            for key, allocation in allocations.items():
                try:
                    self.per_step[key] = max(0, limits.remaining(db, allocation, left))
                except BudgetError:
                    self.per_step[key] = 0
        if not reconciled(db, row):
            self.available = 0
            self.per_step = dict.fromkeys(self.per_step, 0)
        self._prices = dict(db.execute("SELECT route,amount FROM prices"))

    def quote(self, binding, source):
        return self._prices.get(_route(binding["sourceId"], binding["model"], source["funding"]))


def routing_snapshot(root, scope=None, allocations=None):
    try:
        if not _active(root):
            return None, None
        with _connection(root) as db:
            return PriceSnapshot(db, scope, allocations), None
    except (ValueError, sqlite3.Error, OSError):
        return None, "budget_unavailable"


def scope(db, contract):
    """Keep the original planning request, repairs and replans in one account scope."""
    if not contract:
        return None
    identity = [str(Path(db).resolve()), contract["requestId"]]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def goal_usage(root, db_path, contract):
    """Owner projection. Never disclose another goal's holds or the shared balance."""
    try:
        if not _active(root):
            return None
        with _connection(root) as db:
            unit = _balance(db)["unit"]
            row = db.execute(
                "SELECT count(*) AS n, count(actual) AS settled, sum(actual) AS spent, "
                "sum(CASE WHEN actual IS NULL THEN reserved ELSE 0 END) AS held "
                "FROM charges WHERE scope=?", (scope(db_path, contract),)).fetchone()
            extra = limits.projection(db, scope(db_path, contract), (row["held"] or 0) + (row["spent"] or 0))
            if not reconciled(db, _balance(db)):
                extra.update(availableMicros="0", reconciliationRequired=True)
            if not row["n"]:
                return {"state": "empty", **extra, **({"unit": unit} if extra else {})}
            return {**extra, "state": "recorded", "unit": unit, "pendingCount": row["n"] - row["settled"],
                    "heldMicros": str(row["held"]), "settledCount": row["settled"],
                    "spentMicros": str(row["spent"]) if row["settled"] else None}
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return {"state": "unavailable"}
