"""Evaluate skill candidates and verify aggregate claims against per-case evidence."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable


@dataclass(frozen=True)
class SkillCandidate:
    candidate_id: str
    seat: str
    version: str
    prompt_text: str
    parent_id: str | None = None
    mutation_note: str = ""


@dataclass(frozen=True)
class EvalOutcome:
    case_id: str
    passed: bool
    cost_usd: float
    latency_ms: int
    trace_note: str = ""


@dataclass(frozen=True)
class EvaluatedCandidate:
    candidate: SkillCandidate
    pass_rate: float
    avg_cost_usd: float
    p95_latency_ms: int
    passed_cases: frozenset[str]
    outcomes: tuple[EvalOutcome, ...] = field(default_factory=tuple)
    # Full frozen case set this evaluation covered. evaluate_candidate always
    # fills it; hand-built instances may leave it empty, in which case the
    # promotion gate derives it from outcomes and rejects the candidate if
    # coverage cannot be verified at all.
    case_ids: frozenset[str] = field(default_factory=frozenset)


EvaluatorFn = Callable[[SkillCandidate], list[EvalOutcome]]


def _p95(vals: list[int]) -> int:
    if not vals:
        return 0
    s = sorted(vals)
    idx = max(0, min(len(s) - 1, math.ceil(len(s) * 0.95) - 1))
    return int(s[idx])


def _require_nonempty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string, got {value!r}")
    return value


def _validate_candidate(candidate: SkillCandidate) -> None:
    if not isinstance(candidate, SkillCandidate):
        raise ValueError(f"candidate must be a SkillCandidate, got {type(candidate).__name__}")
    _require_nonempty_str(candidate.candidate_id, "candidate_id")
    _require_nonempty_str(candidate.seat, "seat")
    _require_nonempty_str(candidate.version, "version")
    if not isinstance(candidate.prompt_text, str):
        raise ValueError(f"prompt_text must be a string, got {candidate.prompt_text!r}")
    if candidate.parent_id is not None:
        _require_nonempty_str(candidate.parent_id, "parent_id")
    if not isinstance(candidate.mutation_note, str):
        raise ValueError(f"mutation_note must be a string, got {candidate.mutation_note!r}")


def _validate_outcome(outcome: Any) -> EvalOutcome:
    """Strict per-outcome validation. No silent clamping: bad numbers raise."""
    if not isinstance(outcome, EvalOutcome):
        raise ValueError(f"evaluator outcome must be EvalOutcome, got {type(outcome).__name__}")
    case_id = outcome.case_id
    if not isinstance(case_id, str) or not case_id.strip() or case_id != case_id.strip():
        raise ValueError(f"case_id must be a non-empty string without surrounding whitespace, got {case_id!r}")
    if type(outcome.passed) is not bool:
        raise ValueError(f"passed must be a bool for case {case_id}, got {outcome.passed!r}")
    cost = outcome.cost_usd
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        raise ValueError(f"cost_usd must be a number for case {case_id}, got {cost!r}")
    if not math.isfinite(cost) or cost < 0:
        raise ValueError(f"cost_usd must be finite and >= 0 for case {case_id}, got {cost!r}")
    latency = outcome.latency_ms
    if isinstance(latency, bool) or not isinstance(latency, int):
        raise ValueError(f"latency_ms must be an int for case {case_id}, got {latency!r}")
    if latency < 0:
        raise ValueError(f"latency_ms must be >= 0 for case {case_id}, got {latency!r}")
    if not isinstance(outcome.trace_note, str):
        raise ValueError(f"trace_note must be a string for case {case_id}, got {outcome.trace_note!r}")
    return outcome


def _validate_expected_case_ids(expected_case_ids: Iterable[str]) -> frozenset[str]:
    if isinstance(expected_case_ids, (str, bytes)):
        raise ValueError("expected_case_ids must be an iterable of case_id strings, not a single string")
    ids = list(expected_case_ids)
    for cid in ids:
        if not isinstance(cid, str) or not cid.strip() or cid != cid.strip():
            raise ValueError(f"expected_case_ids entries must be non-empty strings, got {cid!r}")
    if len(set(ids)) != len(ids):
        dupes = sorted({cid for cid in ids if ids.count(cid) > 1})
        raise ValueError(f"expected_case_ids contains duplicates: {','.join(dupes)}")
    if not ids:
        raise ValueError("expected_case_ids must not be empty")
    return frozenset(ids)


def evaluate_candidate(
    candidate: SkillCandidate,
    evaluator_fn: EvaluatorFn,
    *,
    expected_case_ids: Iterable[str] | None = None,
) -> EvaluatedCandidate:
    """Evaluate one candidate on the frozen suite.

    Raises ValueError on any malformed outcome, on duplicate case_id (a pass
    record can never mask a fail record for the same case), and — when
    expected_case_ids is given — on any missing/extra case versus the frozen set.
    """
    _validate_candidate(candidate)
    expected = _validate_expected_case_ids(expected_case_ids) if expected_case_ids is not None else None
    outcomes = evaluator_fn(candidate)
    if not isinstance(outcomes, (list, tuple)):
        raise ValueError(
            f"Evaluator must return a list of EvalOutcome for {candidate.candidate_id}, "
            f"got {type(outcomes).__name__}"
        )
    if not outcomes:
        raise ValueError(f"Evaluator returned 0 outcomes for {candidate.candidate_id}")
    validated = [_validate_outcome(o) for o in outcomes]

    seen: set[str] = set()
    dupes: set[str] = set()
    for o in validated:
        if o.case_id in seen:
            dupes.add(o.case_id)
        seen.add(o.case_id)
    if dupes:
        raise ValueError(
            f"Evaluator returned duplicate case_id(s) for {candidate.candidate_id}: {','.join(sorted(dupes))}"
        )

    case_ids = frozenset(seen)
    if expected is not None and case_ids != expected:
        missing = sorted(expected - case_ids)
        extra = sorted(case_ids - expected)
        raise ValueError(
            f"Evaluator coverage mismatch for {candidate.candidate_id}: "
            f"missing={','.join(missing) or '-'} extra={','.join(extra) or '-'}"
        )

    passed_ids = frozenset(o.case_id for o in validated if o.passed)
    pass_rate = round(len(passed_ids) / len(validated), 6)
    avg_cost = round(sum(float(o.cost_usd) for o in validated) / len(validated), 8)
    p95_lat = _p95([o.latency_ms for o in validated])
    return EvaluatedCandidate(
        candidate=candidate,
        pass_rate=pass_rate,
        avg_cost_usd=avg_cost,
        p95_latency_ms=p95_lat,
        passed_cases=passed_ids,
        outcomes=tuple(validated),
        case_ids=case_ids,
    )


def _metrics_problems(ev: EvaluatedCandidate) -> list[str]:
    """Validate an EvaluatedCandidate's aggregate metrics and internal consistency.

    Returns a list of problem tags; empty means the record is trustworthy enough
    to gate on. Catches hand-built records that bypass evaluate_candidate.
    """
    problems: list[str] = []
    if not isinstance(ev, EvaluatedCandidate):
        return ["not_evaluated_candidate"]
    try:
        _validate_candidate(ev.candidate)
    except ValueError:
        problems.append("invalid_candidate")
    pr = ev.pass_rate
    if isinstance(pr, bool) or not isinstance(pr, (int, float)) or not math.isfinite(pr) or not (0.0 <= pr <= 1.0):
        problems.append("invalid_pass_rate")
    cost = ev.avg_cost_usd
    if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0:
        problems.append("invalid_avg_cost")
    lat = ev.p95_latency_ms
    if isinstance(lat, bool) or not isinstance(lat, int) or lat < 0:
        problems.append("invalid_p95_latency")
    if not isinstance(ev.passed_cases, (frozenset, set)) or not all(
        isinstance(c, str) and c.strip() for c in ev.passed_cases
    ):
        problems.append("invalid_passed_cases")
    if not isinstance(ev.case_ids, (frozenset, set)) or not all(
        isinstance(c, str) and c.strip() for c in ev.case_ids
    ):
        problems.append("invalid_case_ids")
    return problems


def _aggregate_problems(ev: EvaluatedCandidate, valid_outcomes: list[EvalOutcome]) -> list[str]:
    """Recompute pass_rate / avg_cost_usd / p95_latency_ms from raw outcomes and
    flag any declared aggregate that disagrees.

    Tolerances only absorb evaluate_candidate's rounding (pass_rate to 6dp,
    avg_cost_usd to 8dp) plus float noise; they are far too small to move a
    promotion decision. p95 must match exactly. Non-numeric / non-finite /
    bool declared values disagree by definition (also caught as invalid
    metrics by _metrics_problems, but render_pr_proposal reaches here without
    that check, so never let isclose raise on them).
    """
    problems: list[str] = []
    n = len(valid_outcomes)
    expected_pass_rate = sum(1 for o in valid_outcomes if o.passed) / n
    expected_avg_cost = sum(float(o.cost_usd) for o in valid_outcomes) / n
    expected_p95 = _p95([o.latency_ms for o in valid_outcomes])

    pr = ev.pass_rate
    if isinstance(pr, bool) or not isinstance(pr, (int, float)) or not math.isfinite(pr) \
            or not math.isclose(pr, expected_pass_rate, rel_tol=0.0, abs_tol=1e-6):
        problems.append("pass_rate_disagrees_with_outcomes")
    cost = ev.avg_cost_usd
    if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) \
            or not math.isclose(cost, expected_avg_cost, rel_tol=1e-9, abs_tol=1e-8):
        problems.append("avg_cost_disagrees_with_outcomes")
    lat = ev.p95_latency_ms
    if isinstance(lat, bool) or not isinstance(lat, int) or lat != expected_p95:
        problems.append("p95_latency_disagrees_with_outcomes")
    return problems


def _verified_case_set(ev: EvaluatedCandidate) -> tuple[frozenset[str] | None, list[str]]:
    """Return (case_set, problems). case_set is None when coverage is unverifiable
    or the record is internally inconsistent (duplicate outcomes, passed_cases
    disagreeing with raw outcomes, passed_cases outside the covered set, or
    aggregate metrics disagreeing with the raw outcomes they claim to summarize)."""
    problems: list[str] = []
    outcome_ids: list[str] = []
    outcome_passed: set[str] = set()
    valid_outcomes: list[EvalOutcome] = []
    for o in ev.outcomes:
        try:
            _validate_outcome(o)
        except ValueError:
            problems.append("invalid_outcome")
            continue
        valid_outcomes.append(o)
        outcome_ids.append(o.case_id)
        if o.passed:
            outcome_passed.add(o.case_id)
    if len(set(outcome_ids)) != len(outcome_ids):
        dupes = sorted({cid for cid in outcome_ids if outcome_ids.count(cid) > 1})
        problems.append(f"duplicate_case_id:{','.join(dupes)}")

    declared = frozenset(ev.case_ids) if isinstance(ev.case_ids, (frozenset, set)) else frozenset()
    from_outcomes = frozenset(outcome_ids)
    if declared and from_outcomes and declared != from_outcomes:
        problems.append("case_ids_disagree_with_outcomes")
    case_set = declared or from_outcomes
    if not case_set:
        problems.append("case_coverage_unverifiable")
        return None, problems
    passed = frozenset(ev.passed_cases) if isinstance(ev.passed_cases, (frozenset, set)) else frozenset()
    if not passed <= case_set:
        problems.append("passed_cases_outside_case_set")
    if from_outcomes and passed != frozenset(outcome_passed):
        # Hand-built passed_cases claiming passes the raw outcomes do not show.
        problems.append("passed_cases_disagree_with_outcomes")
    if not valid_outcomes:
        # Declared case_ids alone cannot verify the aggregate metrics the gate
        # decides on; without raw outcomes the record is unverifiable.
        problems.append("aggregates_unverifiable_no_outcomes")
    elif not problems:
        # Only recompute over a clean outcome list (no invalid/duplicate rows,
        # coverage and passed_cases already consistent).
        problems.extend(_aggregate_problems(ev, valid_outcomes))
    if problems:
        return None, problems
    return case_set, problems
