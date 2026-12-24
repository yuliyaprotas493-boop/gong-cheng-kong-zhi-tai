"""Optional prospective design for the existing private, offline preference replay.

The caller retains the fingerprint returned *before* holdout begins. This is a
trusted-local receipt, not an external timestamp or an execution permission.
"""
from dataclasses import asdict
from pathlib import Path
from hashlib import sha256
import time

import company_field
import decision_record as ledger
import decision_learning as learning
from decision_record import _text, _time, group_ids


def _binding(config, db, scope):
    return learning.learning_loop.fingerprint([
        "private-preference-scope", str(Path(config).resolve()), str(Path(db).resolve()), asdict(scope)])


def _family(name):
    return group_ids("design", family=_text(name))[-1]


def _unstarted(db, scope, cutoff, end):
    # A corrected host clock must not allow a plan for already sealed observations.
    # Same private partition/audience as decision_samples; do not retrieve answers.
    path, _ = ledger._partition(db, scope.owner, scope.project)
    try:
        with ledger._open(path) as conn:
            exists = conn.execute("""SELECT 1 FROM decisions WHERE sealed>=? AND sealed<?
                AND json_extract(body,'$.prediction.audience')=? AND json_extract(body,'$.subject')=?
                AND json_extract(body,'$.project')=? LIMIT 1""",
                (cutoff, end, ledger._digest(asdict(scope)), scope.owner, scope.project)).fetchone()
    except FileNotFoundError:
        exists = None
    if exists or time.time() >= cutoff:
        raise ValueError("holdout already started")


# File-level identity also pins helper implementations used by score/eligibility.
_METHOD_FILES = tuple("backend/orca/" + name + ".py" for name in (
    "decision_evaluate", "decision_trial_plan", "decision_learning", "decision_observer",
    "decision_samples", "decision_record", "decision_outcomes", "decision_host", "owner_memory",
    "scoped_memory")) + ("scripts/learning_loop.py", "scripts/subtraction_gate.py",
                         "backend/evolution/gepa_evaluation.py")


def _method_id(root):
    return learning.learning_loop.fingerprint(["personal-offline-design-v2", *(
        [name, sha256((root / name).read_bytes()).hexdigest()] for name in _METHOD_FILES)])


def _versions():
    return [*learning._versions(), _method_id(Path(__file__).resolve().parents[2])]


def register(file, config, db, scope, cutoff, end, families, minimum):
    if (type(families) is not list or not 1 <= len(families) <= 4096
            or type(minimum) is not int or not 5 <= minimum <= len(families)):
        raise ValueError("declare independent families and a sufficient minimum")
    groups = sorted({_family(f) for f in families})
    if len(groups) != len(families):
        raise ValueError("duplicate declared family")
    versions = _versions()
    now = int(time.time())
    if not now < _time(cutoff) < _time(end):
        raise ValueError("registration must precede holdout")
    _unstarted(db, scope, cutoff, end)
    plan = dict(schema=1, kind="local-personal-offline", subjectProject=_binding(config, db, scope),
                registeredAt=now, cutoff=cutoff, end=end, familyIds=groups, minimum=minimum,
                versions=versions, baseline="recent", candidate="context")
    company_field.save(file, plan)
    _unstarted(db, scope, cutoff, end)
    return dict(studyDesign="preregistered", manifest=learning.learning_loop.fingerprint(plan),
                cutoff=cutoff, end=end, families=len(groups), minimum=minimum, active=False)


def read(file, fingerprint, config, db, scope, cutoff, end):
    plan = company_field.load(file)
    if (not isinstance(plan, dict) or set(plan) != {"schema", "kind", "subjectProject", "registeredAt",
            "cutoff", "end", "familyIds", "minimum", "versions", "baseline", "candidate"}
            or fingerprint != learning.learning_loop.fingerprint(plan) or type(plan["schema"]) is not int or plan["schema"] != 1
            or plan["kind"] != "local-personal-offline" or plan["subjectProject"] != _binding(config, db, scope)
            or (plan["cutoff"], plan["end"]) != (cutoff, end)
            or not _time(plan["registeredAt"]) < _time(cutoff) < _time(end)
            or plan["versions"] != _versions()
            or (plan["baseline"], plan["candidate"]) != ("recent", "context")):
        raise ValueError("not the pinned design for this project, window and policies")
    groups, minimum = plan["familyIds"], plan["minimum"]
    if (type(groups) is not list or not 1 <= len(groups) <= 4096 or type(minimum) is not int
            or not 5 <= minimum <= len(groups)
            or any(type(g) is not str or len(g) != 64 or any(c not in "0123456789abcdef" for c in g)
                   for g in groups) or groups != sorted(set(groups))):
        raise ValueError("invalid declared family policy")
    return plan


def coverage(plan, batch, unavailable, forecasts):
    expected = set(plan["familyIds"])
    observed, answered, paired = set(), set(), set()
    unknown = 0
    for c in batch:
        if c.at >= plan["cutoff"]:
            group = _family(c.family)
            observed.add(group)
            if c.attributed:
                answered.add(group)
                if all(forecasts[name][c.event][0] is not None for name in ("recent", "candidate")):
                    paired.add(group)
    for c in unavailable:
        if c.at >= plan["cutoff"]:
            if len(c.groups) == 3:
                observed.add(c.groups[2])
            else:
                unknown += 1
    # Never discard an unexpected family or withdraw a missing one to improve a score.
    gaps, extra = len(expected-observed), len(observed-expected)
    n = len(expected & paired)
    reasons = [r for bad, r in ((gaps, "unobserved-planned-family"), (extra, "unplanned-family"),
               (unknown, "unknown-family"), (n < plan["minimum"], "below-registered-minimum")) if bad]
    return dict(declared=len(expected), observed=len(observed), missing=gaps, unexpected=extra,
                unknown=unknown, independentAnswers=len(expected & answered), pairedFamilies=n, minimum=plan["minimum"]), reasons
