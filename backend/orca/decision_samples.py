"""Private, current owner choices. The host verifies the live grant at each
entry. An audit event is never a recall source; only the current note is.
"""
from dataclasses import asdict
import json

import decision_record as ledger
import owner_memory as notes
from scoped_memory import Fact, ScopedMemory

_SCHEMA = """CREATE TABLE IF NOT EXISTS choice_samples(
    id TEXT PRIMARY KEY, goal TEXT NOT NULL, audience TEXT NOT NULL,
    request TEXT NOT NULL, domain TEXT NOT NULL, context TEXT NOT NULL,
    options TEXT NOT NULL, sealed INTEGER NOT NULL, influenced INTEGER NOT NULL,
    document TEXT NOT NULL, family TEXT NOT NULL) STRICT"""


def _audience(scope):
    value = notes._audience(scope)
    if (scope.seat, scope.purpose) != ("zhongshu.1", "choice-history"):
        raise PermissionError("invalid choice audience")
    return value


def _verified(db, scope, decision, now):
    ids = dict(subject=scope.owner, project=scope.project, request_id=decision["request_id"],
               version=decision["version"])
    path, key = ledger._identity(db, **ids)
    try:
        with ledger._open(path) as conn:
            row = conn.execute("SELECT body,sealed FROM decisions WHERE key=?", (key,)).fetchone()
    except FileNotFoundError:
        row = None
    if not row or dict(json.loads(row[0]), sealed_at=row[1]) != decision or now <= row[1]:
        raise ValueError("a prior sealed observation is required")
    prediction = decision.get("prediction") or {}
    if (prediction.get("audience") != ledger._digest(asdict(scope))
            or len(decision["options"]) != 2 or decision["action_allowed"]):
        raise PermissionError("different choice scope or unsupported observation")
    return ids


def record(db, goal_id, scope, decision, choice, now, *, shown=(), document, family, once=False):
    """Store one response per sealed observation. Retry after an interrupted
    import reuses the original event time, and cannot replace edits or tombstones.
    """
    audience = _audience(scope)
    ids = _verified(db, scope, decision, ledger._time(now))
    if type(once) is not bool or notes._text(choice, 1024) not in decision["options"]:
        raise ValueError("invalid choice")
    for field in (document, family, *decision["options"]):
        notes._text(field, 1024)
    ref = ledger._digest("choice", decision["key"])
    args = dict(**ids, event_id=ref, source="user", choice=choice, now=now, shown=shown,
                owner_binding=ledger._digest(notes._text(goal_id, 256), audience, document, family))
    if once:
        return ledger.feedback(db, **args, scope="once")
    prediction = decision["prediction"]
    with notes._store(db, goal_id, write=True, create=True) as conn:
        conn.execute(_SCHEMA)
        old = conn.execute("SELECT goal FROM choice_samples WHERE id=?", (ref,)).fetchone()
        if not old:
            count = conn.execute("SELECT count(*) FROM notes WHERE goal=? AND version=1",
                                 (goal_id,)).fetchone()[0]
            if count >= 128:
                raise ValueError("owner memory capacity exceeded")
        first = ledger.feedback(db, **args, scope="project")
        if old:
            return False
        known = now if first else next(e["known_at"] for e in ledger.outcomes(db, **ids)
                                       if e["event_id"] == ref)
        if known > now:
            raise ValueError("choice event in future")
        conn.execute("INSERT INTO choice_samples VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (ref, goal_id, audience, ids["request_id"], prediction["domain"],
                      prediction["context"], json.dumps(decision["options"]),
                      decision["sealed_at"], int(bool(shown)), document, family))
        conn.execute("INSERT INTO notes VALUES(?,?,1,?,?,?,?,?)",
                     (goal_id, ref, "本人明确选择", "当前项目", audience, choice, known))
        return True


def _rows(db, scope, now):
    audience = _audience(scope)
    ledger._time(now)
    with notes._store(db, "choice-history") as conn:
        if conn is None or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='choice_samples'").fetchone():
            return []
        # Rank before time and tombstone filtering. A withdrawal or a newer
        # correction never makes an old answer eligible again.
        return [dict(row) for row in conn.execute("""
            WITH ranked AS (
              SELECT c.*, n.version, n.text, n.known,
                row_number() OVER (PARTITION BY c.request ORDER BY c.sealed DESC,
                                   c.rowid DESC, n.version DESC) AS pos
              FROM choice_samples c JOIN notes n
                ON n.goal=c.goal AND n.id=c.id AND n.audience=c.audience
              WHERE c.audience=?
            )
            SELECT * FROM ranked WHERE pos=1 AND text IS NOT NULL AND known<=?
            ORDER BY known DESC,id""", (audience, now))]


class _History(ScopedMemory):
    def __init__(self, current):
        super().__init__()
        self.current = current

    def compile(self, scope, **kwargs):
        if not self.current():
            raise PermissionError("owner choices changed")
        return super().compile(scope, **kwargs)


def history(db, scope, now):
    """Short-lived, scope-bound index for one observation at this timestamp."""
    rows = _rows(db, scope, now)
    memory = _History(lambda: rows == _rows(db, scope, now))
    memory.grant(scope, expires_at=now+1)
    refs = []
    for row in rows:
        if row["influenced"]:
            continue
        ref, known = row["id"], row["known"]
        event = dict(event_id=ref, request_id=row["request"], domain=row["domain"],
                     context=row["context"], choice=row["text"], source="user", scope="project",
                     shown=[], options=json.loads(row["options"]), known_at=known, effective_at=known)
        memory.put(scope, Fact(ref, row["version"], json.dumps(event, ensure_ascii=False),
                               ref, valid_from=known, known_at=known))
        refs.append(ref)
        if len(refs) == 256:
            break
    return memory, tuple(refs)


def cases(db, scope, now):
    """Return version-bound private cases for freeze/replay only."""
    from decision_learning import Case
    rows = _rows(db, scope, now)

    class CurrentChoices(list):
        def assert_current(self):
            if rows != _rows(db, scope, now):
                raise PermissionError("owner choices changed")

    return CurrentChoices(Case(event=ledger._digest(row["id"], row["version"]),
                               project=scope.project, domain=row["domain"], context=row["context"],
                               request=row["request"], document=row["document"], family=row["family"],
                               options=tuple(json.loads(row["options"])), at=row["sealed"],
                               known=row["known"], choice=row["text"], influenced=bool(row["influenced"]))
                          for row in reversed(rows))
