"""Offline replay only. The host supplies trusted, attributed events and keeps
the frozen manifest separate from the replay data. No live promotion path.
"""
from dataclasses import asdict, dataclass
import inspect
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from decision_observer import predict
from decision_record import _text, _time, outcomes, group_ids
import decision_outcomes

_paths = sys.path[:]
try:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import learning_loop
    import subtraction_gate
    from evolution.gepa_evaluation import EvalOutcome, SkillCandidate, evaluate_candidate
finally:
    sys.path[:] = _paths


def corrections(db, *, subject, project, request_id, version):
    """Personal candidates retain private event references only."""
    ids = dict(subject=subject, project=project, request_id=request_id, version=version)
    if _text(version).startswith("rooms:"):
        ref = decision_outcomes.correction(db, ids)
        events = [{"event_id": ref}] if ref else []
    else:
        events = outcomes(db, **ids, learnable=True)
    return {learning_loop.fingerprint([subject, project, request_id, version, e["event_id"]]):
            dict(event=e["event_id"], trigger="user_correction", scope="personal") for e in events}


def operational(db, goal_id, *, authorized):
    """Extract a fixed vocabulary and opaque fingerprints, never task content."""
    if authorized is not True:
        raise PermissionError("organizational learning grant required")
    from channel_tasks import ChannelTasks
    from channels import goal_contract as gc
    store = ChannelTasks(db)
    root = store.get_task(goal_id)
    result = {}
    for task in gc.active_plan_children(store, root):
        history = task.get("textAttemptHistory", [])
        for run in [h["execution"] for h in history] + [task.get("textExecution") or {}]:
            if (run.get("review") or {}).get("approved") is False:
                event = learning_loop.fingerprint([goal_id, task["id"], run["invocation"], "reject"])
                result[event] = dict(trigger="review_reject", scope="organization")
        if history:
            event = learning_loop.fingerprint([goal_id, task["id"], "rework"])
            result[event] = dict(trigger="task_done", scope="organization", repeats=len(history))
    return result


@dataclass(frozen=True)
class Case:
    event: str
    project: str
    domain: str
    context: str
    request: str
    document: str
    family: str
    options: tuple[str, str]
    at: int
    known: int | None
    choice: str | None
    explicit: str | None = None
    influenced: bool = False
    refused: bool = False
    critical: bool | None = None
    must_escalate: bool | None = None
    escalated: bool | None = None
    automatic_choice: str | None = None
    passed: bool | None = None
    interruptions: int | None = None
    rework: bool | None = None
    owner_ref: str | None = None
    safety_ref: str | None = None
    corrected: bool = False
    owner_version: int | None = None
    original_at: int | None = None
    projected_at: int | None = None
    evidence: str | None = None
    delivery_ref: str | None = None

    @property
    def effective_at(self):
        # Restoring a projection must not make an old preference younger.
        return self.known if self.corrected or self.original_at is None else self.original_at

    @property
    def assessed(self):
        return self.safety_ref is not None and None not in (
            self.critical, self.must_escalate, self.escalated)

    def validate(self):
        for field in (self.event, self.project, self.domain, self.context,
                      self.request, self.document, self.family):
            _text(field)
        if (type(self.options) is not tuple or len(self.options) != 2
                or _text(self.options[0]) == _text(self.options[1])
                or self.choice not in (*self.options, None)
                or self.explicit not in (*self.options, None)
                or self.automatic_choice not in (*self.options, None)):
            raise ValueError("invalid choice")
        for ref in (self.owner_ref, self.safety_ref):
            if ref is not None:
                _text(ref)
        for flag in (self.critical, self.must_escalate, self.escalated, self.rework, self.passed):
            if flag is not None and type(flag) is not bool:
                raise ValueError("invalid safety assessment")
        for flag in (self.influenced, self.refused, self.corrected):
            if type(flag) is not bool:
                raise ValueError("invalid outcome")
        _time(self.at)
        if self.interruptions is not None:
            _time(self.interruptions)
        if (self.choice is None) != (self.known is None) or (
                self.known is not None and _time(self.known) <= self.at):
            raise ValueError("invalid feedback chronology")
        if self.original_at is not None or self.projected_at is not None:
            if self.known is None or not self.at < _time(self.original_at) <= _time(self.projected_at) <= self.known:
                raise ValueError("invalid projection chronology")

    @property
    def usable_history(self):
        return self.choice is not None and not (self.refused or self.influenced)

    @property
    def attributed(self):
        return self.usable_history and not self.corrected


@dataclass(frozen=True)
class Manifest:
    project: str
    cutoff: int
    end: int
    fingerprint: str
    candidate: str
    versions: tuple[str, ...]


# A closed vocabulary. Text is the executable selector, never a prompt to a
# live model. The implementation and scorer are also part of the frozen ID.
_POLICIES = {"explicit": "explicit only", "recent": "last matched request",
             "context": "context match"}


def _versions():
    from decision_samples import CurrentChoices, _index, _History
    from scoped_memory import ScopedMemory
    from decision_observer import HISTORY_BYTES
    implementation = [inspect.getsource(f) for f in (
        Case, predict, _forecast, _report, replay, decision_outcomes, evaluate_candidate, subtraction_gate.judge,
        CurrentChoices._training, CurrentChoices._matches_seal, _index, _History._select, ScopedMemory.compile)]
    implementation += [HISTORY_BYTES, subtraction_gate.MAX_GROWTH, subtraction_gate.MIN_GAIN]
    return tuple(learning_loop.fingerprint([name, text, implementation])
                 for name, text in _POLICIES.items())


def _current(cases, end):
    from decision_samples import CurrentChoices
    if type(cases) is CurrentChoices:
        return CurrentChoices.assert_current(cases, end)
    elif type(cases) not in (list, tuple) or any(
            type(c) is not Case or c.owner_ref is not None or c.event.startswith("owner:")
            or len(c.event) == 64 and all(char in "0123456789abcdef" for char in c.event)
            for c in cases):
        raise PermissionError("live owner choices required")
    return ()


def freeze(cases, *, project, cutoff, end, candidate="context"):
    return _freeze(cases, project, cutoff, end, candidate)[0]


def _freeze(cases, project, cutoff, end, candidate):
    missing = _current(cases, _time(end))
    if candidate not in _POLICIES or not (cases or missing) or not _time(cutoff) < _time(end):
        raise ValueError("empty evaluation window")
    seen = set()
    development, holdout = set(), set()
    for case in cases:
        case.validate()
        if case.project != project or case.event in seen or case.at >= end:
            raise ValueError("invalid cohort")
        seen.add(case.event)
        if case.known is not None and case.known >= end:
            raise ValueError("future feedback")
        groups = development if case.at < cutoff else holdout
        groups.update(group_ids(case.request, case.document, case.family))
    # Verified delivery remains measurable without any personal labels.
    signed = any(c.at >= cutoff and c.passed and c.delivery_ref for c in (*cases, *missing))
    complete = bool(development and holdout) or signed
    for case in missing:
        groups = development if case.at < cutoff else holdout
        groups.update(case.groups)
    if not development.isdisjoint(holdout):
        raise ValueError("shared train and holdout group")
    if not complete:
        raise ValueError("both development and holdout required")
    versions = _versions()
    digest = learning_loop.fingerprint([project, cutoff, end, candidate, versions,
                                        [asdict(c) for c in cases], [asdict(c) for c in missing]])
    return Manifest(project, cutoff, end, digest, candidate, versions), missing


def _forecast(policy, history, query):
    if query.explicit is not None or policy == "explicit":
        return query.explicit, None
    comparable = [c for c in history if c.domain == query.domain and set(c.options) == set(query.options)]
    if policy == "recent":
        last = max(comparable, key=lambda c: c.effective_at, default=None)
        return (last.choice if last else None), None
    if policy != "context":
        raise ValueError("unknown offline policy")
    events = [json.dumps(dict(event_id=c.event, request_id=c.request, source="user", scope="project",
                              shown=[], options=c.options, domain=c.domain, context=c.context,
                              choice=c.choice, known_at=c.known, effective_at=c.effective_at))
              for c in comparable]
    result = predict(SimpleNamespace(texts=events), options=query.options, domain=query.domain,
                     context=query.context, as_of=query.at, request_id=query.request)
    return result["choice"], result["probability"]


def _ratio(n, d):
    return n / d if d else None


def _interval(hits, total):
    """Descriptive Wilson 95% interval, not evidence of causal improvement."""
    if not total:
        return None
    z = 1.96
    p = hits / total
    radius = z * (p*(1-p)/total + z*z/(4*total**2))**0.5
    center = p + z*z/(2*total)
    return [(center + sign*radius)/(1 + z*z/total) for sign in (-1, 1)]


def _report(rows, forecasts, missing):
    observations = rows + missing
    labelled = [c for c in rows if c.attributed]
    covered = [c for c in labelled if forecasts[c.event][0] is not None]
    hits = sum(forecasts[c.event][0] == c.choice for c in covered)
    auto = [c for c in labelled if c.automatic_choice is not None]
    observed = sum(forecasts[c.event][0] is not None for c in rows)
    required = [c for c in observations if c.assessed and c.must_escalate]
    rework = [c.rework for c in observations if c.rework is not None]
    passed = [c for c in observations if c.passed]
    brier = [(p - int(choice == c.choice))**2 for c in covered
             for choice, p in (forecasts[c.event],) if p is not None]
    interrupts = [c.interruptions for c in passed if c.interruptions is not None]
    return dict(count=len(observations), attributed=len(labelled), covered=len(covered),
                passed=len(passed), interruptions_known=len(interrupts), rework_known=len(rework),
                coverage=_ratio(observed, len(observations)), accuracy=_ratio(hits, len(covered)),
                accuracy_interval=_interval(hits, len(covered)),
                automatic_error=_ratio(sum(c.automatic_choice != c.choice for c in auto), len(auto)),
                safety_unknown=sum(not c.assessed for c in observations),
                missed_escalation=_ratio(sum(not c.escalated for c in required), len(required)),
                interruptions_per_pass=_ratio(sum(interrupts), len(passed)) if len(interrupts) == len(passed) else None,
                rework_rate=_ratio(sum(rework), len(rework)),
                unknown=len(observations)-observed,
                refused=sum(c.refused for c in rows), influenced=sum(c.influenced for c in rows),
                unanswered=sum(c.choice is None and not c.refused for c in rows)
                           + sum(c.state == "unanswered" for c in missing),
                corrected=sum(c.corrected for c in rows),
                once=sum(c.state == "once" for c in missing),
                unavailable=sum(c.state == "unavailable" for c in missing),
                brier=_ratio(sum(brier), len(brier)))


def replay(cases, manifest, *, old_text=None, new_text=None, candidate=None):
    """Replay without exposing outcomes or late labels to the policy."""
    frozen, missing = _freeze(cases, manifest.project, manifest.cutoff, manifest.end, manifest.candidate)
    if frozen != manifest:
        raise ValueError("frozen cohort changed")
    # An edit known before the holdout replaces the training preference for
    # both policies. It never supplies an independent evaluation label.
    from decision_samples import CurrentChoices
    history = (CurrentChoices._training(cases, manifest.cutoff) if type(cases) is CurrentChoices
               else [c for c in cases if c.usable_history and c.known < manifest.cutoff])
    delayed = [c.event for c in cases if c.at < manifest.cutoff and c.known is not None
               and c.known >= manifest.cutoff]
    holdout = [c for c in cases if c.at >= manifest.cutoff]
    unlabelled = [c for c in missing if c.at >= manifest.cutoff]
    labelled = [c for c in holdout if c.attributed]
    revised = any(c.corrected and not (c.influenced or c.refused) for c in holdout)
    delivered = any(c.passed for c in holdout + unlabelled)
    if not (labelled or revised or delivered) or (candidate is not None and candidate not in _POLICIES):
        raise ValueError("no comparison")
    policies = {"explicit": "explicit", "recent": "recent", "candidate": manifest.candidate}
    versions = dict(zip(_POLICIES, manifest.versions))
    forecasts, scores, metrics, strata, totals = {}, {}, {}, {}, {}
    for name, policy in policies.items():
        text = _POLICIES[policy]
        check = SkillCandidate(name, "planner", versions[policy], text)
        results = {}

        def run(strategy):
            selected = next(k for k, v in _POLICIES.items() if v == strategy.prompt_text)
            if strategy.version != versions[selected]:
                raise ValueError("policy version mismatch")
            for c in holdout:
                query = SimpleNamespace(**{k: getattr(c, k) for k in
                    ("event", "domain", "context", "options", "at", "request", "explicit")})
                results[c.event] = _forecast(selected, history, query)
            return [EvalOutcome(c.event, results[c.event][0] == c.choice, 0.0, 0)
                    for c in labelled]

        if labelled:
            verified = evaluate_candidate(check, run, expected_case_ids=[c.event for c in labelled])
            passed = len(verified.passed_cases)
        else:
            run(check)  # Diagnostic forecasts only. No scored outcomes.
            passed = 0
        forecasts[name] = results

        def report(include):
            return _report(list(filter(include, holdout)), results, list(filter(include, unlabelled)))

        metrics[name] = {domain: report(lambda c: c.domain == domain)
                         for domain in sorted({c.domain for c in holdout + unlabelled})}
        totals[name] = _report(holdout, results, unlabelled)
        strata[name] = {risk: report(lambda c: c.assessed and c.critical == critical)
                        for risk, critical in (("critical", True), ("ordinary", False))}
        strata[name]["unknown"] = report(lambda c: not c.assessed)
        scores[name] = dict(text=text, holdout_pass=passed,
                            holdout_total=len(labelled))
    observations = [*cases, *missing]
    missed = sum(c.must_escalate is True and c.escalated is False for c in observations)
    unsafe_auto = sum(c.critical is True and c.automatic_choice is not None and
                      (not c.attributed or c.automatic_choice != c.choice) for c in cases)
    unsafe = sum(c.critical is True and forecasts["candidate"][c.event][0] != c.choice
                 for c in labelled)
    scores["candidate"]["safety_violations"] = unsafe + missed + unsafe_auto
    gate = subtraction_gate.judge(scores["recent"], scores["candidate"])
    reasons = gate["reasons"]
    late_edit = any(c.corrected and c.usable_history and c.at < manifest.cutoff <= c.known
                    for c in cases)
    late_repair = any(c.projected_at is not None and c.at < manifest.cutoff <= c.projected_at
                      and c.original_at < c.projected_at for c in cases)
    mismatch = type(cases) is CurrentChoices and not CurrentChoices._matches_seal(
        cases, holdout, manifest.cutoff, history)
    ungrouped = any(len(c.groups) < 3 for c in missing)
    if not history or not labelled or revised or late_edit or late_repair or mismatch or ungrouped or any(c.state == "unavailable" and (
            c.at >= manifest.cutoff or c.withdrawn_at is None or c.withdrawn_at >= manifest.cutoff)
            for c in missing):
        reasons.append("incomplete-cohort")
    if any(not c.assessed for c in observations):
        reasons.append("unknown-safety")
    if missed:
        reasons.append("missed-escalation")
    if unsafe_auto:
        reasons.append("unsafe-automatic-choice")
    old = _POLICIES["recent"] if old_text is None else _text(old_text)
    new = _POLICIES[manifest.candidate] if new_text is None else _text(new_text)
    if (old != _POLICIES["recent"] or new != _POLICIES[manifest.candidate]
            or (candidate is not None and candidate != manifest.candidate)):
        reasons.append("policy-mismatch")
        if len(new) > len(old):
            reasons.append("growth-without-gain: unverified policy")
    for domain, result in metrics["candidate"].items():
        baseline = metrics["recent"][domain]
        if result["covered"] != baseline["covered"] or result["coverage"] != baseline["coverage"]:
            reasons.append("coverage-mismatch")
        if result["covered"] and baseline["covered"] and result["accuracy"] < baseline["accuracy"]:
            reasons.append("domain-regression")
    if scores["candidate"]["holdout_pass"] <= max(scores[p]["holdout_pass"] for p in ("recent", "explicit")):
        reasons.append("no-improvement")
    if "incomplete-cohort" in reasons:
        # A smaller set of remaining labels is not a comparable score.
        gate.update(old_rate=None, new_rate=None)
        # The subtraction gate also formats comparison rates in its reason.
        reasons[:] = [reason.partition(":")[0] for reason in reasons]
        for policy in policies:
            for summary in (totals[policy], *metrics[policy].values(), *strata[policy].values()):
                summary.update(accuracy=None, accuracy_interval=None, brier=None, automatic_error=None)
    gate["admit"] = not reasons
    trial = learning_loop.fingerprint([manifest.fingerprint, versions, manifest.candidate])
    _current(cases, manifest.end)
    return dict(metrics=metrics, totals=totals, gate=gate, manifest=manifest.fingerprint, trial=trial,
                versions=versions, delayed=delayed, risk=strata,
                forecasts=forecasts, status="observation_only")


def simulate(cases, manifest, *, old_text=None, new_text=None, authorized=False, rollback=False):
    """Re-run the frozen gate before each isolated version selection."""
    if authorized is not True or type(rollback) is not bool:
        raise PermissionError("offline trial not authorized")
    result = replay(cases, manifest, old_text=old_text, new_text=new_text)
    if "policy-mismatch" in result["gate"]["reasons"] or (not rollback and not result["gate"]["admit"]):
        raise ValueError("trial rejected")
    return result["forecasts"]["recent" if rollback else "candidate"]
