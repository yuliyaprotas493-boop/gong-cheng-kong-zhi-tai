"""Private append-only observations. Only trusted adapters supply identity,
source, timestamp and authorized evidence. Never use a record as a grant.
"""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import stat


def _text(value):
    if type(value) is not str or not value.strip() or len(value) > 1024:
        raise ValueError("invalid decision field")
    return value


def _time(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("invalid decision time")
    return value


def _strings(values):
    if type(values) not in (tuple, list) or len(values) > 256:
        raise ValueError("invalid decision list")
    return [_text(v) for v in values]


def _json(data):
    result = json.dumps(data, ensure_ascii=False, allow_nan=False,
                        sort_keys=True, separators=(',', ':'))
    if len(result.encode()) > 65536:
        raise ValueError("decision exceeds record limit")
    return result


def _digest(*values):
    return hashlib.sha256(_json(values).encode()).hexdigest()


def _identity(db, subject, project, request_id, version):
    ledger = Path(db).resolve()
    owner = _digest(str(ledger), _text(subject), _text(project))
    key = _digest(owner, _text(request_id), _text(version))
    return ledger.parent / '.decisions' / (owner + '.sqlite'), key


@contextmanager
def _open(path, *, create=False, write=False):
    if create:
        path.parent.mkdir(mode=0o700, exist_ok=True)
    directory = path.parent.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_mode & 0o077:
        raise ValueError("private decision directory required")
    if create:
        try:
            path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1:
        raise ValueError("invalid private decision file")
    mode = 'rw' if write else 'ro'
    with closing(sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True)) as conn, conn:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        if create:
            conn.execute("CREATE TABLE IF NOT EXISTS decisions("
                         "key TEXT PRIMARY KEY, body TEXT NOT NULL, sealed INTEGER NOT NULL)")
            conn.execute("CREATE TABLE IF NOT EXISTS events("
                         "event TEXT PRIMARY KEY, key TEXT NOT NULL, body TEXT NOT NULL,"
                         "known INTEGER NOT NULL)")
            conn.execute("CREATE INDEX IF NOT EXISTS by_decision ON events(key)")
        yield conn


def seal(db, *, subject, project, request_id, version, input_version, policy_version,
         samples, options, risks, recommendation, action_allowed, stop_reason,
         reopen, now, prediction=None):
    """Persist once. A replay may advance the clock, never change the inputs."""
    path, key = _identity(db, subject, project, request_id, version)
    _time(now)
    choices = _strings(options)
    if (len(set(choices)) != len(choices) or type(action_allowed) is not bool
            or (recommendation is not None and recommendation not in choices)):
        raise ValueError("inconsistent decision")
    if type(samples) not in (tuple, list) or len(samples) > 256:
        raise ValueError("invalid evidence")
    refs = []
    for ref, rev in samples:
        if type(rev) is not int or rev < 1:
            raise ValueError("invalid evidence version")
        refs.append((_text(ref), rev))
    body = _json(dict(key=key, subject=subject, project=project, request_id=request_id,
                      version=version, input_version=_text(input_version),
                      policy_version=_text(policy_version), samples=refs, options=choices,
                      risks=_strings(risks), recommendation=recommendation,
                      action_allowed=action_allowed, stop_reason=_text(stop_reason),
                      reopen=_text(reopen), prediction=prediction))
    with _open(path, create=True, write=True) as conn:
        row = conn.execute("SELECT body,sealed FROM decisions WHERE key=?", (key,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO decisions VALUES(?,?,?)", (key, body, now))
        elif row[0] != body or now < row[1]:
            raise ValueError("decision replay conflict")
        else:
            now = row[1]
    return dict(json.loads(body), sealed_at=now)


def feedback(db, *, subject, project, request_id, version, event_id, source, choice,
             scope, now, shown=()):
    """Return True only on the first attributable choice, never on a retry."""
    if source != 'user' or choice is None:
        return False
    if scope not in ('once', 'project'):
        raise ValueError("invalid feedback scope")
    path, key = _identity(db, subject, project, request_id, version)
    body = _json(dict(source=source, event_id=_text(event_id), choice=_text(choice),
                      scope=scope, shown=_strings(shown)))
    try:
        with _open(path, write=True) as conn:
            row = conn.execute("SELECT body,sealed FROM decisions WHERE key=?", (key,)).fetchone()
            if not row or _time(now) < row[1]:
                raise ValueError("feedback requires prior seal")
            if not set([choice, *shown]).issubset(json.loads(row[0])['options']):
                raise ValueError("unknown option")
            old = conn.execute("SELECT key,body FROM events WHERE event=?", (event_id,)).fetchone()
            if old:
                if old != (key, body):
                    raise ValueError("feedback replay conflict")
                return False
            conn.execute("INSERT INTO events VALUES(?,?,?,?)", (event_id, key, body, now))
            return True
    except FileNotFoundError:
        raise ValueError("feedback requires prior seal") from None


def outcomes(db, *, subject, project, request_id, version, learnable=False):
    """Internal audit only. Material recall requires a separate current grant."""
    path, key = _identity(db, subject, project, request_id, version)
    try:
        with _open(path) as conn:
            rows = conn.execute("SELECT body,known FROM events WHERE key=? ORDER BY rowid", (key,))
            events = [dict(json.loads(body), known_at=known) for body, known in rows]
    except FileNotFoundError:
        return []
    if learnable:
        return [e for e in events if e['scope'] == 'project' and not e['shown']]
    return events
