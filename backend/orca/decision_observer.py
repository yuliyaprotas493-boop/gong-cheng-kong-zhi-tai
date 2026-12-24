"""Observation mode for the trusted host. No live route, client or task writes.
Only the host can ingest user events into a granted personal history partition.
"""
from dataclasses import asdict
import json

from decision_record import _digest, _identity, _learnable, _open, _strings, _text, _time, seal
from scoped_memory import Fact
from decision_rooms import research
from decision_tradeoff import EVIDENCE_RULE

HISTORY_BYTES = 32768


def predict(bundle, *, options, domain, context, as_of, request_id):
    """Binary choices only. Same context receives twice the weight. Older
    choices receive half weight after 30 days. Laplace smoothing is a baseline,
    not a calibration claim. Abstain on insufficient or conflicting evidence.
    """
    _time(as_of)
    _text(domain)
    _text(context)
    _text(request_id)
    pair = _strings(options)
    unknown = dict(choice=None, probability=None, examples=0, counterexamples=0)
    if len(set(pair)) != 2 or len(pair) != 2:
        return unknown
    events = {}
    for text in bundle.texts:
        try:
            event = json.loads(text)
        except (ValueError, RecursionError):
            continue
        if (type(event) is not dict or event.get("domain") != domain
                or event.get("source") != "user" or event.get("scope") != "project"
                or event.get("shown") != [] or event.get("choice") not in pair
                or event.get("options") not in (pair, pair[::-1])
                or event.get("request_id") == request_id):
            continue
        if any(type(event.get(k)) is not str or not event[k].strip()
               for k in ("event_id", "request_id", "context")):
            continue
        effective, known = event.get("effective_at"), event.get("known_at")
        if not all(type(t) is int and 0 <= t < as_of for t in (effective, known)):
            continue
        key = event["event_id"]
        if events.setdefault(key, event) != event:
            raise ValueError("ambiguous user event")
    # Corrections to the same choice replace earlier labels at this cutoff.
    latest = {}
    for event in sorted(events.values(), key=lambda e: (e["known_at"], e["effective_at"])):
        key = event["request_id"]
        prior = latest.get(key)
        if prior and prior["known_at"] == event["known_at"] and prior["choice"] != event["choice"]:
            return unknown
        latest[key] = event
    unknown["examples"] = len(latest)
    counts = dict.fromkeys(pair, 0)
    for event in latest.values():
        similar = 2 if event["context"] == context else 1
        recent = 2 if as_of-event["effective_at"] <= 30*86400 else 1
        counts[event["choice"]] += similar*recent
    a, b = pair
    if len(latest) < 2 or counts[a] == counts[b]:
        return unknown
    winner = max(counts, key=counts.get)
    return dict(choice=winner, examples=len(latest),
                probability=(counts[winner]+1)/(sum(counts.values())+2),
                counterexamples=sum(e["choice"] != winner for e in latest.values()))


def _scope(memory, scope, subject, project, now):
    if ((scope.owner, scope.project, scope.purpose, scope.visibility)
            != (subject, project, "choice-history", "personal")):
        raise PermissionError("wrong observation scope")
    memory.compile(scope, required=(), now=now)


def _previous(path, key):
    try:
        with _open(path) as conn:
            row = conn.execute("SELECT body FROM decisions WHERE key=?", (key,)).fetchone()
            if row:
                return json.loads(row[0]).get("prediction") or {}
    except FileNotFoundError:
        pass
    return {}


def import_choice(db, *, memory, scope, subject, project, request_id, version, event_id, now):
    """Explicit, granted import of one recorded human choice. The trusted host
    controls the mapping. Never derive attribution from user or model prose.
    """
    _scope(memory, scope, subject, project, now)
    path, key = _identity(db, subject, project, request_id, version)
    with _open(path) as conn:
        row = conn.execute("SELECT d.body,e.body,e.known FROM decisions d "
                           "JOIN events e ON d.key=e.key WHERE d.key=? AND e.event=?",
                           (key, _text(event_id))).fetchone()
        if not row or row[2] > now:
            raise ValueError("missing choice")
        decision, event = json.loads(row[0]), json.loads(row[1])
        if not _learnable(conn, event, request_id, key, version):
            return None
    prediction = decision.get("prediction") or {}
    if (prediction.get("audience") != _digest(asdict(scope))
            or "domain" not in prediction or "context" not in prediction):
        return None
    event.update(domain=prediction["domain"], context=prediction["context"],
                 request_id=request_id, options=decision["options"],
                 known_at=row[2], effective_at=row[2])
    ref = _digest(key, event_id)
    memory.put(scope, Fact(ref, 1, json.dumps(event), key, known_at=row[2], valid_from=row[2]))
    return ref


def observe(db, *, subject, project, request_id, version, input_version, policy_version,
            now, memory, scope, refs, domain, context, candidates, weights,
            inquiry, budget, authorized=False, changes_action=False, opinions=(),
            independent_of=(), planned=0, as_of=None, safety=None, groups=None):
    """Record a simulation. For replay, use the original cutoff and current ACL."""
    _scope(memory, scope, subject, project, now)
    if as_of is None:
        previous = _previous(*_identity(db, subject, project, request_id, version))
        as_of = previous.get("as_of", now)
    cutoff = as_of
    bundle = memory.compile(scope, required=(), optional=refs, now=now, as_of=cutoff,
                            max_bytes=HISTORY_BYTES)
    # No personal data or first-round opinions are passed into compare().
    room = research(candidates=candidates, weights=weights, inquiry=inquiry,
                   budget=budget, authorized=authorized,
                   changes_action=changes_action, opinions=opinions,
                   independent_of=independent_of, planned=planned)
    result, plan = room["professional"], room["consultation"]
    names = [c.name for c in candidates]
    personal = predict(bundle, options=names, domain=domain, context=context,
                       as_of=cutoff, request_id=request_id)
    assessment = result["assessments"]
    fingerprint = _digest(_text(input_version), asdict(scope), domain, context, cutoff,
                          assessment, weights, asdict(inquiry), asdict(budget),
                          [asdict(o) for o in opinions], independent_of, planned,
                          authorized, changes_action, _digest(bundle.texts))
    return seal(db, subject=subject, project=project, request_id=request_id,
                version=version, input_version=fingerprint, policy_version=policy_version,
                samples=bundle.refs, options=names, risks=[c.failure for c in candidates],
                recommendation=result["recommendation"], action_allowed=False,
                stop_reason=plan["reason"], reopen="changed evidence, constraints or weights",
                now=now, safety=safety, prediction=dict(as_of=cutoff, domain=domain, context=context,
                                         audience=_digest(asdict(scope)),
                                         personal=personal,
                                         professional=result, consultation=plan, evidenceRule=EVIDENCE_RULE,
                                         assessments=assessment,
                                         **({"groups": groups} if groups is not None else {})))
