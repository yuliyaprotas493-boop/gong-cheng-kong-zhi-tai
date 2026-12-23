"""Read-only delivery evidence and personal candidates for offline evaluation.

Only active owner revisions enter here. No task content, advice, choice text
or notification payload is returned. Delivery never enters the history index.
"""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import sqlite3
import time

import decision_record as ledger


def _timestamp(value):
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError("missing timezone")
    return at.timestamp()


def _interruptions(store, root, children, signed):
    """One blocking owner inbox request per ID, including resolved requests.

    Count neither passive notifications nor optional blind responses. Compare
    durable inbox records with the complete per-goal event stream so missing
    or truncated data cannot silently turn into zero interruptions.
    """
    goal = root["id"]
    ids = {goal, *(c["id"] for c in children)}
    kinds = {"approval", "question"}
    items = {}
    for key, item in store._data["attention"].items():
        if item.get("task_id") in ids and item["type"] in kinds:
            if (item["id"] != key or item["state"] != "resolved"
                    or not _timestamp(item["created_at"]) <= _timestamp(item["resolved_at"]) <= signed):
                return None
            items[key] = item["task_id"], item["type"]
    opened, closed = {}, {}
    cursor = 0
    completed = False
    while True:
        page = store.mobile_events_since(goal, cursor)
        if page["resetRequired"] or page["cursor"] <= cursor:
            return None
        for event in page["items"]:
            if event["seq"] != cursor + 1:
                return None
            cursor += 1
            if (event["taskId"] == goal and event["kind"] == "task_state"
                    and event.get("stateTo") == "completed"):
                completed = event["revision"] == root["revision"] and _timestamp(event["at"]) == signed
            if event["kind"] in ("attention_opened", "attention_closed") and event["attentionType"] in kinds:
                target = opened if event["kind"] == "attention_opened" else closed
                ref = event["attentionId"]
                if ref in target or _timestamp(event["at"]) > signed:
                    return None
                target[ref] = event["taskId"], event["attentionType"]
        if not page["more"]:
            return len(items) if completed and cursor == page["latest"] and opened == closed == items else None


def _live(db, scope, row, root):
    import decision_host as host
    import mobile_goal

    goal = row["goal"]
    bound = root["goalContract"]["delegationBinding"]
    if (bound["subject"], bound["project"], bound["generation"]) != (scope.owner, scope.project, scope.generation):
        raise ValueError("different delegation")
    path = bound["config"]
    config = mobile_goal.wake.read_config(path)
    enrolled = next(r for r in config["goals"] if r["id"] == goal)
    rule = enrolled["delegation"]
    if (Path(config["db"]).resolve() != Path(db).resolve() or host._scope(rule) != scope
            or rule["request"] != row["request"]):
        raise ValueError("different enrollment")
    room = host._binding(db, enrolled)
    if not room or room["document"] != row["document"] or room["family"] != row["family"]:
        raise ValueError("different room")
    _, key = ledger._identity(db, **host._ids(rule, room["version"]))
    if row["id"] != ledger._digest("choice", key):
        raise ValueError("different observation")
    live, current, store, loaded = mobile_goal._access(
        path, goal, enrolled["authorizationDigest"], readonly=True, observe_only=True)
    if live != config or current != enrolled or loaded[0] != root:
        raise ValueError("changed during measurement")
    return live, current, store, loaded


_ERRORS = (KeyError, TypeError, ValueError, StopIteration, OSError, RuntimeError,
           AttributeError, sqlite3.Error, OverflowError)


def _rooms(db, bindings):
    """Resolve only sealed room identifiers. Never access personal notes."""
    import owner_memory as notes
    if not bindings:
        return {}
    with notes._store(db, "choice-history") as conn:
        if conn is None or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rooms'").fetchone():
            return {}
        result = {}
        for ref, (request, version) in bindings.items():
            rows = conn.execute("SELECT goal,document,family FROM rooms WHERE version=? LIMIT 2",
                                (version,)).fetchall()
            if len(rows) == 1:
                result[ref] = dict(rows[0], id=ref, request=request)
        return result


def delivery(db, scope, rows, choices, missing, bindings, now):
    """Scan only bound goals. An owner answer is optional for sign-off."""
    if not Path(db).is_file():
        return choices, missing
    from channel_tasks import ChannelTasks, ChannelTaskError
    try:
        rooms = _rooms(db, bindings)
        goals = {r["goal"] for r in rows} | {r["goal"] for r in rooms.values()}
        if not goals:
            return choices, missing
        store = ChannelTasks.scan_goals(db, goals)
    except (*_ERRORS, ChannelTaskError):
        return choices, missing
    answers = [_project(store, db, scope, row, case, now)
               for row, case in zip(reversed(rows), choices)]
    other = tuple(_project(store, db, scope, rooms[c.ref], c, now) if c.ref in rooms else c
                  for c in missing)
    return answers, other


def _rework(children):
    """Use the same persisted attempt histories as the repair dispatcher."""
    histories = [c.get("textAttemptHistory", []) for c in children]
    if histories and all(type(h) is list for h in histories):
        return any(histories)


def _project(roots, db, scope, row, case, now):
    """A delayed result is available only after signature and fresh proof."""
    from channel_tasks import ChannelTaskError
    from delegated_goal import evidence
    try:
        root = roots.get_task(row["goal"])
        if root["state"] != "completed":
            return case
        signed = _timestamp(root["updated_at"])
        if not case.at <= signed <= now:
            return case
        config, enrolled, store, (_, goal, children) = _live(db, scope, row, root)
        if type(goal["acceptanceEvidence"]) is not str or not goal["acceptanceEvidence"].strip():
            return case
        proof = evidence(config, enrolled, root, readonly=True)
        if (proof["phase"] != "user_accepted" or not proof["snapshot"]
                or proof["snapshot"] != goal["acceptanceSnapshot"]):
            return case
        return replace(case, passed=True, interruptions=_interruptions(store, root, children, signed),
                       rework=_rework(children), delivery_ref=ledger._digest(proof["snapshot"], signed))
    except (*_ERRORS, ChannelTaskError):
        return case


def correction(db, ids):
    """Derive a candidate from the active revision only, never audit feedback."""
    import decision_host as host
    import decision_samples as samples
    from channel_tasks import ChannelTasks, ChannelTaskError
    try:
        path, key = ledger._identity(db, **ids)
        with ledger._open(path) as conn:
            version = conn.execute("SELECT json_extract(body,'$.policy_version') FROM decisions "
                                   "WHERE key=?", (key,)).fetchone()
        if not version:
            return None
        scope = host._scope(dict(subject=ids["subject"], project=ids["project"],
                                 generation=int(version[0])))
        now = int(time.time())
        ref = ledger._digest("choice", key)
        # Read only the binding before checking this goal's current grant.
        with samples.notes._store(db, "choice-history") as conn:
            if conn is None or not samples._has_samples(conn):
                return None
            meta = conn.execute("""SELECT goal,id,request,document,family FROM choice_samples
                WHERE id=? AND audience=? AND request=? AND influenced=0""",
                (ref, samples._audience(scope), ids["request_id"])).fetchone()
            if not meta:
                return None
        root = ChannelTasks.goal_view(db, meta["goal"]).get_task(meta["goal"])
        _live(db, scope, meta, root)
        row, = samples._rows(db, scope, now, request=ids["request_id"])
        if row["version"] < 2 or any(row[k] != meta[k] for k in meta.keys()):
            return None
        with ledger._open(path) as conn:
            case = samples._case(conn, row, scope)
        _live(db, scope, row, root)
        if case.usable_history and [row] == samples._rows(db, scope, now, request=ids["request_id"]):
            return case.event
    except (*_ERRORS, ChannelTaskError):
        return None


def comparison_issues(history, labelled, forecasts):
    """Only training inputs and independently scored labels can add votes.
    Retain all other observations for risk reporting and cross-split checks.
    """
    seen = set()
    for row in (*history, *labelled):
        groups = ledger.group_ids(row.request, row.document, row.family)
        if seen.intersection(groups):
            yield "repeated-group"
            yield "incomplete-cohort"
            break
        seen.update(groups)
    for row in labelled:
        old = forecasts["recent"][row.event][0]
        new = forecasts["candidate"][row.event][0]
        if (old is None) != (new is None):
            yield "coverage-mismatch"
            break
