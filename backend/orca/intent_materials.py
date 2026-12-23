"""A fixed goal carries a private index reference, never a copy of its grant.

Every sender must have a live index in this process. A trusted host can rebuild
it after restart by resubmitting the same authorized request. A durable tombstone
also invalidates copies already bound by another worker process.
"""
from pathlib import Path
import os
import sqlite3
import time
from weakref import WeakValueDictionary

import decision_record as records

_indexes = WeakValueDictionary()


def _location(db, owner):
    ledger = Path(db).resolve()
    return ledger.parent / ".decisions" / (owner + ".sqlite")


def bind(db, channel, contract, decision, materials):
    from intent_entry import digest
    memory, scope, required = materials
    required = tuple(required)
    now = int(time.time())
    bundle = memory.compile(scope, required=required, now=now)
    fingerprint = digest([scope.partition, bundle.model_input])
    if decision["input_version"] != digest([channel, digest(contract), "execute", bundle.refs, fingerprint]):
        raise ValueError("intent materials changed during registration")
    path, _ = records._identity(db, decision["subject"], decision["project"],
                                decision["request_id"], decision["version"])
    token = digest([decision["key"], decision["input_version"], scope.generation])
    with records._open(path, write=True) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS material_leases("
                     "token TEXT PRIMARY KEY, revoked INTEGER NOT NULL)")
        conn.execute("INSERT OR IGNORE INTO material_leases VALUES(?,0)", (token,))
        if conn.execute("SELECT revoked FROM material_leases WHERE token=?", (token,)).fetchone()[0]:
            raise ValueError("material authority retired")

    def invalidate():
        with records._open(path, write=True) as conn:
            conn.execute("UPDATE material_leases SET revoked=1 WHERE token=?", (token,))

    memory.watch(scope, token, required, invalidate)
    _indexes[(os.getpid(), token)] = memory
    memory.check_binding(token, now)
    return {"owner": path.stem, "token": token, "digest": digest([bundle.refs, fingerprint])}


def require_current(db, goal):
    from intent_entry import digest
    if "intentMaterials" not in goal:
        return
    try:
        link = goal["intentMaterials"]
        token, owner = link["token"], link["owner"]
        if db is None or any(len(k) != 64 or set(k) - set("0123456789abcdef") for k in (owner, token)):
            raise ValueError("invalid material binding")
        index = _indexes[(os.getpid(), token)]
        bundle = index.check_binding(token, int(time.time()))
        if digest([bundle.refs, digest([bundle.scope.partition, bundle.model_input])]) != link["digest"]:
            raise ValueError("material snapshot changed")
        with records._open(_location(db, owner)) as conn:
            if conn.execute("SELECT revoked FROM material_leases WHERE token=?", (token,)).fetchone() == (0,):
                return
    except (KeyError, TypeError, OSError, ValueError, sqlite3.Error):
        pass
    raise ValueError("current material grant required")
