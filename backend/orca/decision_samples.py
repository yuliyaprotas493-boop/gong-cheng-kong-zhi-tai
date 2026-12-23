"""Private, current owner choices. The host verifies the live grant at each
entry. An audit event is never a recall source; only the current note is.
"""
from dataclasses import asdict, dataclass
import json

import decision_record as ledger
from decision_record import group_ids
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


def _binding(goal_id, audience, document, family):
    return ledger._digest(notes._text(goal_id, 256), audience,
                          notes._text(document, 1024), notes._text(family, 1024))


def _event(db, goal_id, scope, decision, document, family):
    binding = _binding(goal_id, _audience(scope), document, family)
    ref = ledger._digest("choice", decision["key"])
    events = ledger.outcomes(db, subject=scope.owner, project=scope.project,
                             request_id=decision["request_id"], version=decision["version"])
    for event in events:
        if event["event_id"] == ref:
            if event.get("owner_binding") != binding or event["source"] != "user":
                raise ValueError("choice binding changed")
            return event


def response_state(db, goal_id, scope, decision, *, document, family):
    event = _event(db, goal_id, scope, decision, document, family)
    if not event:
        return "unanswered"
    if event["scope"] == "once":
        return "once"
    # A corrected or withdrawn revision is still a committed projection.
    with notes._store(db, goal_id) as conn:
        if conn is not None and _has_samples(conn):
            row = conn.execute("""SELECT n.text FROM choice_samples c JOIN notes n
                ON n.goal=c.goal AND n.id=c.id AND n.audience=c.audience
                WHERE c.goal=? AND c.id=? AND c.audience=? ORDER BY n.version DESC LIMIT 1""",
                (goal_id, event["event_id"], _audience(scope))).fetchone()
            if row:
                return "project" if row[0] is not None else "withdrawn"
    return "pending"


def recover(db, goal_id, scope, decision, now, *, document, family):
    """Only repair the original project event. No editable response fields."""
    event = _event(db, goal_id, scope, decision, document, family)
    if not event or event["scope"] != "project":
        raise ValueError("project feedback required")
    return record(db, goal_id, scope, decision, event["choice"], now,
                  shown=event["shown"], document=document, family=family)


def record(db, goal_id, scope, decision, choice, now, *, shown=(), document, family, once=False):
    """Store one response per sealed observation. Retry after an interrupted
    import preserves the ledger time but becomes usable only when projected.
    """
    audience = _audience(scope)
    ids = _verified(db, scope, decision, ledger._time(now))
    if type(once) is not bool or notes._text(choice, 1024) not in decision["options"]:
        raise ValueError("invalid choice")
    for field in decision["options"]:
        notes._text(field, 1024)
    ref = ledger._digest("choice", decision["key"])
    args = dict(**ids, event_id=ref, source="user", choice=choice, now=now, shown=shown,
                owner_binding=_binding(goal_id, audience, document, family))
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
        ledger.feedback(db, **args, scope="project")
        if old:
            return False
        committed = _event(db, goal_id, scope, decision, document, family)
        known, shown = committed["known_at"], committed["shown"]
        if known > now:
            raise ValueError("choice event in future")
        conn.execute("INSERT INTO choice_samples VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (ref, goal_id, audience, ids["request_id"], prediction["domain"],
                      prediction["context"], json.dumps(decision["options"]),
                      decision["sealed_at"], int(bool(shown)), document, family))
        conn.execute("INSERT INTO notes VALUES(?,?,1,?,?,?,?,?)",
                     (goal_id, ref, "本人明确选择", "当前项目", audience, choice, now))
        return True


def _has_samples(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='choice_samples'").fetchone()


def _rows(db, scope, now, *, withdrawn=None, request=None):
    audience = _audience(scope)
    ledger._time(now)
    with notes._store(db, "choice-history") as conn:
        if conn is None or not _has_samples(conn):
            return []
        if withdrawn is not None:
            # Keep the time, never the old answer. The training cutoff is
            # chosen later and can be earlier than the snapshot end.
            withdrawn.update(conn.execute("""
                SELECT c.id,n.known FROM choice_samples c JOIN notes n ON n.goal=c.goal
                AND n.id=c.id AND n.audience=c.audience WHERE c.audience=?
                AND n.text IS NULL AND n.known<=?""", (audience, now)))
        # Rank before time and tombstone filtering. A withdrawal or a newer
        # correction never makes an old answer eligible again.
        return [dict(row) for row in conn.execute("""
            WITH ranked AS (
              SELECT c.*, n.version, n.text, n.known,
                (SELECT known FROM notes WHERE goal=c.goal AND id=c.id AND version=1) AS projected,
                row_number() OVER (PARTITION BY c.request ORDER BY c.sealed DESC,
                                   c.rowid DESC, n.version DESC) AS pos
              FROM choice_samples c JOIN notes n
                ON n.goal=c.goal AND n.id=c.id AND n.audience=c.audience
              WHERE c.audience=? AND (? IS NULL OR c.request=?)
            )
            SELECT * FROM ranked WHERE pos=1 AND text IS NOT NULL AND known<=?
            ORDER BY known DESC,id""", (audience, request, request, now))]


class _History(ScopedMemory):
    def __init__(self, current):
        super().__init__()
        self.current = current

    @staticmethod
    def _select(history, cutoff):
        # A repeated observation can have an earlier as_of than the index.
        fact = ScopedMemory._select(history, cutoff)
        return fact if fact and fact.known_at < cutoff else None

    def compile(self, scope, **kwargs):
        if not self.current():
            raise PermissionError("owner choices changed")
        return super().compile(scope, **kwargs)


def history(db, scope, now):
    """Short-lived, scope-bound index for one observation at this timestamp."""
    rows = _verified_rows(db, scope, now)
    memory = _History(lambda: rows == _verified_rows(db, scope, now))
    return _index(memory, scope, now, (case for _, case in rows))


def _index(memory, scope, now, ordered):
    memory.grant(scope, expires_at=now+1)
    refs = []
    for case in ordered:
        if not case.usable_history or case.known >= now:
            continue
        ref, known = case.owner_ref, case.known
        event = dict(event_id=ref, request_id=case.request, domain=case.domain,
                     context=case.context, choice=case.choice, source="user", scope="project",
                     shown=[], options=case.options, known_at=known, effective_at=case.effective_at)
        memory.put(scope, Fact(ref, case.owner_version, json.dumps(event, ensure_ascii=False),
                               ref, valid_from=known, known_at=known))
        refs.append(ref)
        if len(refs) == 256:
            break
    return memory, tuple(refs)


def _case(conn, row, scope):
    """Bind each current revision to the sealed observation and original event."""
    from decision_learning import Case
    result = conn.execute("""SELECT d.body,d.sealed,
        CASE WHEN ?=1 THEN e.body ELSE json_remove(e.body,'$.choice') END,e.known
        FROM decisions d JOIN events e ON e.key=d.key
        WHERE e.event=? AND json_extract(e.body,'$.scope')='project'""",
        (row["version"], row["id"])).fetchone()
    if not result:
        raise PermissionError("missing owner observation")
    decision, event = json.loads(result[0]), json.loads(result[2])
    prediction = decision["prediction"]
    binding = _binding(row["goal"], row["audience"], row["document"], row["family"])
    if (event.get("owner_binding") != binding or event["scope"] != "project"
            or event["source"] != "user" or event["event_id"] != row["id"]
            or bool(event["shown"]) != bool(row["influenced"])
            or row["id"] != ledger._digest("choice", decision["key"])
            or (decision["subject"], decision["project"]) != (scope.owner, scope.project)
            or prediction["audience"] != ledger._digest(asdict(scope))
            or decision["request_id"] != row["request"] or result[1] != row["sealed"]
            or decision["options"] != json.loads(row["options"])
            or prediction["domain"] != row["domain"] or prediction["context"] != row["context"]
            or row["projected"] is None or not result[1] < result[3] <= row["projected"] <= row["known"]
            or (row["version"] == 1 and event["choice"] != row["text"])):
        raise PermissionError("owner observation changed")
    if "groups" in prediction:
        ledger.verified_groups(prediction["groups"], group_ids(row["request"], row["document"], row["family"]))
    safety = ledger._safety(decision["safety"]) if "safety" in decision else {}
    influenced = bool(row["influenced"])
    if not influenced and event.get("exposure_checked") is not True:
        # Pre-upgrade advice wasn't linked to an execution in another mode.
        # A later suggestion never taints a prior choice. Equal integer
        # seconds have no reliable ordering in the old database.
        influenced = bool(conn.execute("""SELECT 1 FROM decisions WHERE key!=? AND sealed<=?
            AND json_extract(body,'$.request_id')=? AND json_extract(body,'$.version') LIKE 'rooms:%'
            LIMIT 1""", (decision["key"], result[3], row["request"])).fetchone())
    return Case(event="owner:" + ledger._digest(row["id"], row["version"]), owner_ref=row["id"],
                project=scope.project, domain=row["domain"], context=row["context"],
                request=row["request"], document=row["document"], family=row["family"],
                options=tuple(decision["options"]), at=row["sealed"], known=row["known"],
                choice=row["text"], influenced=influenced, corrected=row["version"] > 1,
                owner_version=row["version"], original_at=result[3], projected_at=row["projected"],
                evidence=ledger._digest(decision["samples"]),
                critical=safety.get("critical"), must_escalate=safety.get("mustEscalate"),
                escalated=safety.get("escalated"), safety_ref=ledger._digest(safety) if safety else None)


def _verified_rows(db, scope, now):
    rows = _rows(db, scope, now)
    if not rows:
        return []
    path, _ = ledger._partition(db, scope.owner, scope.project)
    with ledger._open(path) as conn:
        conn.execute("BEGIN")
        return [(row, _case(conn, row, scope)) for row in rows]


@dataclass(frozen=True)
class Unlabelled:
    """Sealed safety and verified delivery evidence only. No query, preference or recommendation."""
    ref: str
    at: int
    domain: str
    state: str
    groups: tuple[str, ...]
    withdrawn_at: int | None
    critical: bool | None
    must_escalate: bool | None
    escalated: bool | None
    safety_ref: str | None
    passed: bool | None = None
    interruptions: int | None = None
    rework: bool | None = None
    delivery_ref: str | None = None

    @property
    def assessed(self):
        return self.safety_ref is not None


def _groups(meta, scope, ref, request, version, now):
    # Registered rooms retain group metadata even without a reusable answer.
    # Older adapters may have only the projection or just the sealed request.
    if meta is not None:
        if version.startswith("rooms:") and meta.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rooms'").fetchone():
            rooms = meta.execute("SELECT document,family FROM rooms WHERE version=? LIMIT 2",
                                 (version,)).fetchall()
            if len(rooms) > 1:
                raise ValueError("ambiguous decision room")
            if rooms:
                return group_ids(request, *rooms[0])
        if _has_samples(meta):
            row = meta.execute("""SELECT c.document,c.family FROM choice_samples c
                JOIN notes n USING(goal,id,audience) WHERE c.id=? AND c.audience=? AND c.request=?
                AND n.version=1 AND n.known<=?""", (ref, _audience(scope), request, now)).fetchone()
            if row:
                return group_ids(request, *row)
    return group_ids(request)


def _unlabelled(conn, meta, scope, now, active, withdrawn, bindings):
    # The observation exists independently of whether its label is reusable.
    # Never fetch an event payload for an unlabelled observation.
    rows = conn.execute("""SELECT key,sealed,json_extract(body,'$.prediction.domain'),
            json_extract(body,'$.safety'), json_extract(body,'$.request_id'),
            json_extract(body,'$.version'),json_extract(body,'$.prediction.groups') FROM decisions
        WHERE sealed<=? AND json_extract(body,'$.prediction.audience')=?
            AND json_extract(body,'$.subject')=? AND json_extract(body,'$.project')=?
        ORDER BY sealed,key""", (now, ledger._digest(asdict(scope)), scope.owner, scope.project))
    for key, at, domain, raw, request, version, sealed_groups in rows:
        ref = ledger._digest("choice", key)
        if ref in active:
            active.remove(ref)
            continue
        if version.startswith("rooms:"):
            bindings[ref] = request, version
        event = conn.execute("""SELECT json_extract(body,'$.scope') FROM events
            WHERE key=? AND event=? AND known<=?""", (key, ref, now)).fetchone()
        state = "unanswered" if not event else "once" if event[0] == "once" else "unavailable"
        safety = ledger._safety(json.loads(raw)) if raw is not None else {}
        groups = _groups(meta, scope, ref, request, version, now)
        if sealed_groups is not None:
            groups = ledger.verified_groups(json.loads(sealed_groups), groups)
        yield Unlabelled(ref, at, ledger._text(domain), state, groups, withdrawn.get(ref), safety.get("critical"),
                         safety.get("mustEscalate"), safety.get("escalated"),
                         ledger._digest(safety) if safety else None)
    if active:
        raise PermissionError("missing owner observations")


def _snapshot(db, scope, now):
    withdrawn, bindings = {}, {}
    rows = _rows(db, scope, now, withdrawn=withdrawn)
    path, _ = ledger._partition(db, scope.owner, scope.project)
    try:
        with ledger._open(path) as conn:
            conn.execute("BEGIN")
            choices = [_case(conn, row, scope) for row in reversed(rows)]
            with notes._store(db, "choice-history") as meta:
                missing = tuple(_unlabelled(conn, meta, scope, now, {c.owner_ref for c in choices}, withdrawn, bindings))
        from decision_outcomes import delivery
        return delivery(db, scope, rows, choices, missing, bindings, now)
    except FileNotFoundError:
        if rows:
            raise PermissionError("missing owner observations") from None
        return [], ()


class CurrentChoices(list):
    """A private batch is inseparable from its live source, including on rollback."""
    def __init__(self, db, scope, now):
        self._source = db, scope, now
        choices, self._missing = _snapshot(*self._source)
        super().__init__(choices)

    def _training(self, cutoff):
        # The snapshot is oldest first. Restore the live reference order and
        # apply both limits before selecting a domain or comparing options.
        from decision_observer import HISTORY_BYTES
        scope = self._source[1]
        ordered = [c for c in reversed(self) if c.usable_history and c.known < cutoff]
        memory, refs = _index(ScopedMemory(), scope, cutoff, ordered)
        bundle = memory.compile(scope, required=(), optional=refs, now=cutoff, max_bytes=HISTORY_BYTES)
        included = {ref for ref, _ in bundle.refs}
        return [c for c in ordered if c.owner_ref in included]

    def _matches_seal(self, holdout, cutoff, history):
        # Old projections may have backdated a repair. Check the first
        # holdout's actual references at seal time, without using later
        # responses as training data for the frozen comparison.
        if not holdout:
            return False
        first = min(c.at for c in holdout)
        visible = history if first == cutoff else self._training(first)
        refs = [(c.owner_ref, c.owner_version) for c in visible]
        expected = ledger._digest(refs)
        return all(c.evidence == expected for c in holdout if c.at == first)

    def assert_current(self, end=None):
        choices, missing = _snapshot(*self._source)
        if list(self) != choices or self._missing != missing:
            raise PermissionError("owner choices changed")
        if end is not None and self._source[2] != end - 1:
            # Bind to the exact exclusive end, including unlabelled observations.
            if self._source[2] < end - 1:
                raise ValueError("incomplete observation window")
            current, missing = _snapshot(*self._source[:2], end - 1)
            if choices != current:
                raise ValueError("observation window changed")
        return missing


def cases(db, scope, now):
    return CurrentChoices(db, scope, now)
