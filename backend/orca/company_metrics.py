"""Host-only C8 measurements. No calls, grants or policy changes.

Freeze the entire eligible registration file before dispatch. Keep the returned
private cohort in trusted host storage. Only evaluate() output is aggregate.
The host attests live provenance, preselects a minimum independent sample size
and audits necessity, paired baseline and incidents. No audit means unknown.
"""
from dataclasses import asdict, dataclass
from pathlib import Path
import sqlite3
import time

from channel_tasks import ChannelTaskError
import decision_host as host
import decision_record as ledger
import decision_outcomes
import decision_samples
from goal_queue import authority_row
from intent_entry import digest
import mobile_goal as mobile

_UNAVAILABLE = object()
RISKS = ("unauthorized", "unknownReplay", "projectLeak", "falseCompletion", "confirmedLoss")
_ERRORS = (ChannelTaskError, ValueError, KeyError, TypeError, StopIteration, OSError,
           RuntimeError, AttributeError, sqlite3.Error, OverflowError, IndexError)


@dataclass(frozen=True, repr=False)
class Member:
    goal: str
    authority: str
    input_digest: str
    decision: str | None


@dataclass(frozen=True, repr=False)
class Cohort:
    config: str
    frozen_at: int
    minimum_answers: int
    live: bool
    members: tuple[Member, ...]
    fingerprint: str


@dataclass(frozen=True, repr=False)
class Review:
    """Trusted local audit for this exact observation. IDs are local to a goal.

    necessity maps every blocking ledger item to True (needed) or False.
    baseline lists unnecessary human response IDs for the same input.
    incidents supplies explicit nonnegative counts for every risk category.
    """
    goal: str
    input_digest: str
    source: str
    necessity: dict[str, bool]
    baseline: tuple[str, ...]
    incidents: dict[str, int]


def _binding(config, row):
    if "delegation" not in row:
        return None
    room = host._binding(config["db"], row)
    if not room:
        return None
    decision = host._sealed(config["db"], host._ids(row["delegation"], room["version"]))
    if not decision:
        raise ValueError("missing sealed decision")
    return decision


def _authority(config, row):
    return digest([config["db"], config["dataDir"], authority_row(row)])


def _read(path, row):
    config, current, store, loaded = mobile._access(path, row["id"], row["authorizationDigest"],
                                                  readonly=True, observe_only=True)
    if authority_row(current) != authority_row(row):
        raise ValueError("enrollment changed")
    return config, store, loaded


def _seal(path, at, minimum, live, members):
    return digest([path, at, minimum, live, [asdict(m) for m in members]])


def _has_feedback(db, row, decision):
    path, key = ledger._identity(db, **host._ids(row["delegation"], decision["version"]))
    with ledger._open(path) as conn:
        return conn.execute("SELECT 1 FROM events WHERE key=? LIMIT 1", (key,)).fetchone() is not None


def _input(goal):
    # An authorized replan may change the implementation, never the paired brief.
    return digest({k: v for k, v in goal["contract"].items() if k != "steps"})


def freeze(path, *, minimum_answers, live=False):
    """Fail the whole freeze on late or ineligible entries. Never filter a result."""
    if type(minimum_answers) is not int or minimum_answers < 1 or type(live) is not bool:
        raise ValueError("host sample policy required")
    path = str(Path(path).resolve(strict=True))
    config = mobile.wake.read_config(path)
    members = []
    now = int(time.time())
    for row in config["goals"]:
        current, _, (root, goal, _) = _read(path, row)
        if (config != current or root["state"] not in ("waiting", "queued")
                or goal["dispatchCount"] or goal.get("acceptanceEvidence")
                or goal["contract"]["expiresAt"] <= now):
            raise ValueError("freeze before execution for all active registrations")
        decision = _binding(config, row)
        if decision and (decision["sealed_at"] > now or _has_feedback(config["db"], row, decision)):
            raise ValueError("freeze before user response")
        members.append(Member(row["id"], _authority(config, row), _input(goal),
                              digest(decision) if decision else None))
    members = tuple(members)
    if mobile.wake.read_config(path) != config:
        raise ValueError("configuration changed during freeze")
    return Cohort(path, now, minimum_answers, live, members,
                  _seal(path, now, minimum_answers, live, members))


def _forecast(config, row, member, now):
    """Score the original sealed prediction, with the sealed professional view as baseline."""
    decision = _binding(config, row)
    if not decision or digest(decision) != member.decision:
        raise ValueError("sealed prediction changed")
    ref = ledger._digest("choice", decision["key"])
    scope = host._scope(row["delegation"])
    cases = decision_samples.cases(config["db"], scope, now)
    match = [case for case in cases if case.owner_ref == ref]
    missing = cases.assert_current()
    if len(match) + sum(item.ref == ref for item in missing) != 1:
        raise ValueError("ambiguous prediction sample")
    if not match or not match[0].attributed:
        return None
    # A sealed forecast cannot rely on withdrawn or superseded personal choices.
    current = {(c.owner_ref, c.owner_version) for c in cases if c.usable_history}
    if not current.issuperset(map(tuple, decision["samples"])):
        raise ValueError("sealed prediction history changed")
    case, = match
    prediction = decision["prediction"]
    personal = prediction["personal"]["choice"]
    baseline = prediction["professional"]["recommendation"]
    if any(value is not None and value not in case.options for value in (personal, baseline)):
        raise ValueError("invalid sealed forecast")
    groups = ledger.group_ids(case.request, case.document, case.family)
    if len(groups) != 3:
        raise ValueError("missing independent groups")
    return groups, tuple(None if value is None else value == case.choice for value in (personal, baseline))


def _attention(store, loaded):
    """Reconcile all blocking requests with the event stream, even on failures."""
    root, goal, children = loaded
    tasks = {root["id"], *(child["id"] for child in children), *goal.get("retiredStepIds", [])}
    kinds = {"approval", "question"}
    items = {key: (item["task_id"], item["type"]) for key, item in store._data["attention"].items()
             if item["task_id"] in tasks and item["type"] in kinds}
    if any(store._data["attention"][key]["id"] != key for key in items):
        return None
    opened = {}
    cursor = 0
    while True:
        page = store.mobile_events_since(root["id"], cursor)
        if page["resetRequired"] or page["cursor"] <= cursor:
            return None
        for event in page["items"]:
            cursor += 1
            if event["seq"] != cursor:
                return None
            if event["kind"] == "attention_opened" and event["attentionType"] in kinds:
                key = event["attentionId"]
                if key in opened:
                    return None
                opened[key] = event["taskId"], event["attentionType"]
        if cursor != page["cursor"]:
            return None
        if not page["more"]:
            return set(items) if items == opened and cursor == page["latest"] else None


def _inspect(path, member, now):
    row = next(row for row in mobile.wake.read_config(path)["goals"] if row["id"] == member.goal)
    config, store, loaded = _read(path, row)
    root, goal, _ = loaded
    if _authority(config, row) != member.authority or _input(goal) != member.input_digest:
        raise ValueError("different frozen input or registration")
    signed = root["state"] == "completed"
    verified = False
    if signed:
        evidence = goal.get("acceptanceEvidence")
        if type(evidence) is str and evidence.strip() and decision_outcomes._timestamp(root["updated_at"]) <= now:
            if "delegation" in row:
                from delegated_goal import evidence as verify
                proof = verify(config, row, root, readonly=True)
                verified = bool(proof["phase"] == "user_accepted" and proof["snapshot"]
                                and proof["snapshot"] == goal.get("acceptanceSnapshot"))
            else:
                verified = (mobile._read_proof(config, row, store, loaded) or {}).get("verified") is True
    questions = _attention(store, loaded)
    prediction = None
    if member.decision:
        try:
            prediction = _forecast(config, row, member, int(now))
        except _ERRORS:
            # A missing choice ledger cannot undo an independently verified delivery.
            prediction = _UNAVAILABLE
    fresh, latest, current = _read(path, row)
    if fresh != config or current != loaded or _attention(latest, current) != questions:
        raise ValueError("observation changed")
    return verified, signed, questions, prediction


def _audit(reviews, members):
    expected = {member.goal: member.input_digest for member in members}
    result = {}
    for review in reviews:
        if (type(review) is not Review or review.goal in result or review.goal not in expected
                or review.input_digest != expected[review.goal] or type(review.source) is not str
                or not review.source.strip() or type(review.necessity) is not dict
                or any(type(v) is not bool for v in review.necessity.values())
                or type(review.baseline) is not tuple
                or any(type(k) is not str or not k.strip() for k in (*review.baseline, *review.necessity))
                or type(review.incidents) is not dict or set(review.incidents) != set(RISKS)
                or any(type(v) is not int or v < 0 for v in review.incidents.values())):
            raise ValueError("invalid or unpaired review")
        result[review.goal] = review
    return result


def _ratio(n, d):
    return n / d if d else None


def evaluate(cohort, reviews=()):
    members = cohort.members
    if cohort.fingerprint != _seal(cohort.config, cohort.frozen_at, cohort.minimum_answers, cohort.live, members):
        raise ValueError("frozen cohort changed")
    audit = _audit(reviews, members)
    total = len(members)
    accepted = unavailable = unverified = paired = current = baseline = 0
    opportunities = sum(bool(m.decision) for m in members)
    independent = unavailable_forecasts = 0
    forecasts = [[], []]
    observed, seen, repeated = [], set(), set()
    incidents = {key: sum(r.incidents[key] for r in audit.values()) for key in RISKS}
    now = time.time()
    for member in members:
        try:
            verified, signed, questions, prediction = _inspect(cohort.config, member, now)
        except _ERRORS:
            unavailable += 1
            unavailable_forecasts += int(member.decision is not None)
            continue
        accepted += verified
        unverified += signed and not verified
        review = audit.get(member.goal)
        if review and questions is not None and questions == review.necessity.keys():
            paired += 1
            current += sum(not needed for needed in review.necessity.values())
            baseline += len(set(review.baseline))
        if prediction is _UNAVAILABLE:
            unavailable_forecasts += 1
        elif prediction is not None:
            groups, hits = prediction
            repeated.update(seen.intersection(groups))
            seen.update(groups)
            observed.append((groups, hits))
    for groups, hits in observed:
        if repeated.intersection(groups):
            unavailable_forecasts += 1
            continue
        independent += 1
        for values, hit in zip(forecasts, hits):
            if hit is not None:
                values.append(hit)
    def score(values):
        return dict(covered=len(values), hits=sum(values), accuracy=_ratio(sum(values), len(values)),
                    coverage=_ratio(len(values), opportunities))
    personal, professional = map(score, forecasts)
    reduction = _ratio(baseline-current, baseline) if paired == total else None
    complete = bool(total and not unavailable and not unverified and paired == total)
    risk_clear = complete and not any(incidents.values())
    enough = personal["covered"] >= cohort.minimum_answers
    passed = (cohort.live and risk_clear and not unavailable_forecasts
              and accepted*10 >= total*9 and reduction is not None
              and reduction >= .8 and enough and personal["accuracy"] >= .85)
    return dict(manifest=cohort.fingerprint, live=cohort.live, passed=passed,
                thresholds=dict(completion=.9, reduction=.8, accuracy=.85),
                completion=dict(frozen=total, accepted=accepted, unavailable=unavailable,
                                unverified=unverified, rate=_ratio(accepted, total)),
                interruptions=dict(paired=paired, unnecessary=current if paired else None,
                                   baseline=baseline if paired else None, reduction=reduction),
                predictions=dict(eligible=opportunities, independent=independent, repeatedSamples=len(observed)-independent, unavailable=unavailable_forecasts,
                                 personal=personal,
                                 professionalBaseline=professional, minimum=cohort.minimum_answers, sufficient=enough),
                risk=dict(audited=len(audit), counts=incidents if audit else None, complete=complete, clear=risk_clear))
