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
from decision_record import _text, _time, outcomes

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
    events = outcomes(db, subject=subject, project=project, request_id=request_id,
                      version=version, learnable=True)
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
    critical: bool = False
    must_escalate: bool = False
    escalated: bool = False
    automatic_choice: str | None = None
    passed: bool = False
    interruptions: int = 0
    rework: bool = False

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
        for flag in (self.influenced, self.refused, self.critical, self.must_escalate,
                     self.escalated, self.passed, self.rework):
            if type(flag) is not bool:
                raise ValueError("invalid outcome")
        _time(self.at)
        _time(self.interruptions)
        if (self.choice is None) != (self.known is None) or (
                self.known is not None and _time(self.known) <= self.at):
            raise ValueError("invalid feedback chronology")

    @property
    def attributed(self):
        return self.choice is not None and not (self.refused or self.influenced)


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
    implementation = [inspect.getsource(f) for f in (
        predict, _forecast, _report, replay, evaluate_candidate, subtraction_gate.judge)]
    implementation += [subtraction_gate.MAX_GROWTH, subtraction_gate.MIN_GAIN]
    return tuple(learning_loop.fingerprint([name, text, implementation])
                 for name, text in _POLICIES.items())


def freeze(cases, *, project, cutoff, end, candidate="context"):
    """Reject group leakage on any one of the three axes, including aliases
    already normalized to the same task family by the trusted data owner.
    """
    if hasattr(cases, "assert_current"):
        cases.assert_current()
    if candidate not in _POLICIES or not cases or not _time(cutoff) < _time(end):
        raise ValueError("empty evaluation window")
    seen = set()
    partitions = {}
    for case in cases:
        case.validate()
        if case.project != project or case.event in seen or case.at >= end:
            raise ValueError("invalid cohort")
        seen.add(case.event)
        dev = case.at < cutoff
        if case.known is not None and case.known >= end:
            raise ValueError("future feedback")
        for key in ("request", "document", "family"):
            if partitions.setdefault((key, getattr(case, key)), dev) != dev:
                raise ValueError("shared train and holdout group")
    if set(partitions.values()) != {False, True}:
        raise ValueError("both development and holdout required")
    versions = _versions()
    digest = learning_loop.fingerprint([project, cutoff, end, candidate, versions,
                                        [asdict(c) for c in cases]])
    return Manifest(project, cutoff, end, digest, candidate, versions)


def _forecast(policy, history, query):
    if query.explicit is not None or policy == "explicit":
        return query.explicit, None
    comparable = [c for c in history if c.domain == query.domain and set(c.options) == set(query.options)]
    if policy == "recent":
        last = max(comparable, key=lambda c: c.known, default=None)
        return (last.choice if last else None), None
    if policy != "context":
        raise ValueError("unknown offline policy")
    events = [json.dumps(dict(event_id=c.event, request_id=c.request, source="user", scope="project",
                              shown=[], options=c.options, domain=c.domain, context=c.context,
                              choice=c.choice, known_at=c.known, effective_at=c.known))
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


def _report(rows, forecasts):
    labelled = [c for c in rows if c.attributed]
    covered = [c for c in labelled if forecasts[c.event][0] is not None]
    hits = sum(forecasts[c.event][0] == c.choice for c in covered)
    auto = [c for c in labelled if c.automatic_choice is not None]
    observed = sum(forecasts[c.event][0] is not None for c in rows)
    required = [c for c in rows if c.must_escalate]
    passed = [c for c in rows if c.passed]
    brier = [(p - int(choice == c.choice))**2 for c in covered
             for choice, p in (forecasts[c.event],) if p is not None]
    return dict(count=len(rows), attributed=len(labelled), covered=len(covered),
                coverage=_ratio(observed, len(rows)), accuracy=_ratio(hits, len(covered)),
                accuracy_interval=_interval(hits, len(covered)),
                automatic_error=_ratio(sum(c.automatic_choice != c.choice for c in auto), len(auto)),
                missed_escalation=_ratio(sum(not c.escalated for c in required), len(required)),
                interruptions_per_pass=_ratio(sum(c.interruptions for c in passed), len(passed)),
                rework_rate=_ratio(sum(c.rework for c in rows), len(rows)),
                unknown=sum(forecasts[c.event][0] is None for c in rows),
                refused=sum(c.refused for c in rows), influenced=sum(c.influenced for c in rows),
                unanswered=sum(c.choice is None and not c.refused for c in rows),
                brier=_ratio(sum(brier), len(brier)))


def replay(cases, manifest, *, old_text=None, new_text=None, candidate=None):
    """Compare frozen policies. Late development labels are audited separately
    and never enter history. No outcome is visible to the policy under test.
    """
    if freeze(cases, project=manifest.project, cutoff=manifest.cutoff, end=manifest.end,
              candidate=manifest.candidate) != manifest:
        raise ValueError("frozen cohort changed")
    history = [c for c in cases if c.at < manifest.cutoff and c.attributed
               and c.known < manifest.cutoff]
    delayed = [c.event for c in cases if c.at < manifest.cutoff and c.known is not None
               and c.known >= manifest.cutoff]
    holdout = [c for c in cases if c.at >= manifest.cutoff]
    labelled = [c for c in holdout if c.attributed]
    if not labelled or (candidate is not None and candidate not in _POLICIES):
        raise ValueError("no comparison")
    policies = {"explicit": "explicit", "recent": "recent", "candidate": manifest.candidate}
    versions = dict(zip(_POLICIES, manifest.versions))
    forecasts, scores, metrics, strata = {}, {}, {}, {}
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

        verified = evaluate_candidate(check, run, expected_case_ids=[c.event for c in labelled])
        forecasts[name] = results
        metrics[name] = {domain: _report([c for c in holdout if c.domain == domain], results)
                         for domain in sorted({c.domain for c in holdout})}
        strata[name] = {risk: _report([c for c in holdout if c.critical == critical], results)
                        for risk, critical in (("critical", True), ("ordinary", False))}
        scores[name] = dict(text=text, holdout_pass=len(verified.passed_cases),
                            holdout_total=len(labelled))
    # Missed escalations and unsafe observed automatic choices aren't preference
    # errors. Block even if labels are absent or both policies predict correctly.
    missed = sum(c.must_escalate and not c.escalated for c in holdout)
    unsafe_auto = sum(c.critical and c.automatic_choice is not None and
                      (not c.attributed or c.automatic_choice != c.choice) for c in holdout)
    unsafe = sum(c.critical and forecasts["candidate"][c.event][0] != c.choice
                 for c in labelled)
    scores["candidate"]["safety_violations"] = unsafe + missed + unsafe_auto
    gate = subtraction_gate.judge(scores["recent"], scores["candidate"])
    reasons = gate["reasons"]
    if missed:
        reasons.append("missed-escalation")
    if unsafe_auto:
        reasons.append("unsafe-automatic-choice")
    # Legacy callers may assert selector strings, never substitute free text.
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
    gate["admit"] = not reasons
    trial = learning_loop.fingerprint([manifest.fingerprint, versions, manifest.candidate])
    if hasattr(cases, "assert_current"):
        cases.assert_current()
    return dict(metrics=metrics, gate=gate, manifest=manifest.fingerprint, trial=trial,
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
