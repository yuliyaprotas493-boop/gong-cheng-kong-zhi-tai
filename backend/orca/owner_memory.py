"""Private, versioned owner notes. The authenticated host selects the ledger
and goal. Only its import path may set display source, scope and audience.
No model-derived grants. Withdrawal prevents recall, not forensic erasure.
"""
from contextlib import closing, contextmanager
from dataclasses import astuple
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat
import time

from scoped_memory import Fact, Scope, ScopedMemory


def _text(value, limit):
    if type(value) is not str or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError("invalid memory field")
    value.encode("utf-8")
    return value


def _ref(value):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", _text(value, 128)):
        raise ValueError("invalid memory reference")
    return value


def _audience(scope):
    if type(scope) is not Scope or scope.visibility != "personal":
        raise PermissionError("personal scope required")
    return json.dumps(astuple(scope), separators=(",", ":"))


@contextmanager
def _store(db, goal_id, *, write=False, create=False):
    ledger = Path(db).resolve()
    name = hashlib.sha256(str(ledger).encode()).hexdigest()
    path = ledger.parent / ".owner-memory" / (name + ".sqlite")
    _text(goal_id, 256)
    if create:
        path.parent.mkdir(mode=0o700, exist_ok=True)
    try:
        parent = path.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o077:
            raise ValueError("private memory directory required")
        if create:
            try:
                path.touch(mode=0o600, exist_ok=False)
            except FileExistsError:
                pass
        info = path.lstat()
    except FileNotFoundError:
        if write:
            raise ValueError("memory not current") from None
        yield None
        return
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077:
        raise ValueError("invalid memory file")
    uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if create:
            conn.execute("""CREATE TABLE IF NOT EXISTS notes(
                goal TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL,
                source TEXT NOT NULL, scope TEXT NOT NULL, audience TEXT,
                text TEXT, known INTEGER NOT NULL, PRIMARY KEY(goal,id,version)
                ) STRICT""")
        yield conn


# Resolve the newest revision before filtering. Earlier versions may be
# retained for private audit, but are never fallback values after withdrawal.
_CURRENT = """SELECT id,source,scope,version,text,known FROM notes n
    WHERE goal=? AND version=(SELECT max(version) FROM notes
      WHERE goal=n.goal AND id=n.id) AND text IS NOT NULL"""


def _choice_options(conn, goal_id):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='choice_samples'").fetchone():
        return {}
    return {row["id"]: json.loads(row["options"]) for row in
            conn.execute("SELECT id,options FROM choice_samples WHERE goal=?", (goal_id,))}


def _list(conn, goal_id):
    fields = ("id", "source", "scope", "version", "text")
    options = _choice_options(conn, goal_id)
    items = [{k: row[k] for k in fields} for row in conn.execute(_CURRENT+" ORDER BY id", (goal_id,))]
    for item in items:
        if item["id"] in options:
            item["options"] = options[item["id"]]
    return items


def list_items(db, goal_id):
    """Owner projection. A missing store stays missing on read."""
    with _store(db, goal_id) as conn:
        if conn is None or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notes'").fetchone():
            return []
        return _list(conn, goal_id)


def import_item(db, goal_id, ref, *, source, scope, text, authorized, audience=None):
    """One trusted import per reference. Display-only unless narrowly granted."""
    if authorized is not True:
        raise PermissionError("memory import denied")
    identity = _audience(audience) if audience is not None else None
    data = (_text(source, 128), _text(scope, 128), identity, _text(text, 1024))
    _ref(ref)
    with _store(db, goal_id, write=True, create=True) as conn:
        old = conn.execute("SELECT source,scope,audience,text,version FROM notes "
                           "WHERE goal=? AND id=? ORDER BY version DESC LIMIT 1",
                           (goal_id, ref)).fetchone()
        if old:
            if tuple(old) != (*data, 1):
                raise ValueError("memory import conflict")
        else:
            count = conn.execute("SELECT count(*) FROM notes WHERE goal=? AND version=1",
                                 (goal_id,)).fetchone()[0]
            if count >= 128:
                raise ValueError("owner memory capacity exceeded")
            conn.execute("INSERT INTO notes VALUES(?,?,1,?,?,?,?,?)",
                         (goal_id, ref, *data, int(time.time())))
        return _list(conn, goal_id)


def change(db, goal_id, ref, version, text=None):
    """Compare and append atomically. None is a permanent tombstone."""
    _ref(ref)
    if type(version) is not int or not 1 <= version < 2**63-1:
        raise ValueError("invalid memory version")
    if text is not None:
        _text(text, 1024)
    with _store(db, goal_id, write=True) as conn:
        row = conn.execute("SELECT * FROM notes WHERE goal=? AND id=? ORDER BY version DESC LIMIT 1",
                           (goal_id, ref)).fetchone()
        if not row or row["text"] is None or version != row["version"]:
            raise ValueError("memory not current")
        choices = _choice_options(conn, goal_id).get(ref)
        if text is not None and choices is not None and text not in choices:
            raise ValueError("unknown choice option")
        conn.execute("INSERT INTO notes VALUES(?,?,?,?,?,?,?,?)",
                     (goal_id, ref, version+1, row["source"], row["scope"], row["audience"],
                      text, max(row["known"], int(time.time()))))
        return _list(conn, goal_id)


def recall(db, goal_id, *, memory, scope, now, required=(), optional=(), max_bytes=4096):
    """Verify the live personal grant before selection. An ephemeral index
    prevents stale copies surviving a change in another process.
    """
    audience = _audience(scope)
    memory.compile(scope, required=(), now=now)
    if not all(type(group) in (tuple, list) for group in (required, optional)):
        raise ValueError("invalid recall references")
    refs = tuple(required) + tuple(optional)
    if len(refs) > 128 or len({_ref(ref) for ref in refs}) != len(refs):
        raise ValueError("invalid recall references")
    index = ScopedMemory()
    index.grant(scope, expires_at=now+1)
    with _store(db, goal_id) as conn:
        if conn is not None and refs:
            placeholders = ",".join("?" for _ in refs)
            rows = conn.execute(_CURRENT+" AND audience=? AND known<=? AND id IN ("+placeholders+")",
                                (goal_id, audience, now, *refs))
            for row in rows:
                index.put(scope, Fact(row["id"], row["version"], row["text"],
                                      row["source"], known_at=row["known"]))
        result = index.compile(scope, required=required, optional=optional, now=now, max_bytes=max_bytes)
        memory.compile(scope, required=(), now=now)
        return result
