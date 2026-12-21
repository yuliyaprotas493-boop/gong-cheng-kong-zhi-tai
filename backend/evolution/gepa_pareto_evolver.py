#!/usr/bin/env python3
"""GEPA-inspired Genetic-Pareto reflective skill evolver (Wave 3 / Step 5).

Distills gepa-ai/gepa (ICLR 2026 Oral) for Libu-li (吏部):
- Evaluates candidate skill/prompt mutations on a frozen real-incident eval suite.
- Extracts the true multi-objective Pareto frontier (max pass_rate, min cost, min p95 latency).
- Fail-closed promotion gate: blocks cost bloat and blocks regressions on baseline-passing cases;
  emits a structured Markdown PR proposal for human/Xingbu approval (never auto-overwrites live skills).

Fail-closed input contract (step5 rework,异家族复审必修):
- Evaluator outcomes are strictly validated: duplicate case_id, non-bool passed,
  negative/NaN/Inf/bool/str cost, negative/float/bool latency are all rejected
  with ValueError — never silently clamped to 0.
- A candidate is promotable only if it covers exactly the same frozen case set
  as the baseline (missing / extra / duplicate cases reject promotion), and its
  passed_cases must be consistent with its raw outcomes. The aggregate metrics
  (pass_rate / avg_cost_usd / p95_latency_ms) are likewise recomputed from the
  raw outcomes and any disagreement rejects the record — a hand-built record
  cannot declare a low avg_cost_usd over high-cost outcomes to slip the cost
  cap. Records without raw outcomes cannot have their aggregates verified and
  are rejected as unverifiable.
- A zero-cost baseline does NOT disable the cost gate: the cap is 0 unless the
  caller explicitly passes zero_baseline_cost_allowance_usd.
- render_pr_proposal reports the actual baseline regressions; it never claims
  zero regressions unconditionally.
"""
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


def _dominates(a: EvaluatedCandidate, b: EvaluatedCandidate) -> bool:
    """True iff `a` is at least as good as `b` on all 3 objectives and strictly better on >= 1."""
    ge_all = (
        a.pass_rate >= b.pass_rate
        and a.avg_cost_usd <= b.avg_cost_usd
        and a.p95_latency_ms <= b.p95_latency_ms
    )
    gt_one = (
        a.pass_rate > b.pass_rate
        or a.avg_cost_usd < b.avg_cost_usd
        or a.p95_latency_ms < b.p95_latency_ms
    )
    return ge_all and gt_one


def pareto_frontier(evaluated: list[EvaluatedCandidate]) -> list[EvaluatedCandidate]:
    frontier: list[EvaluatedCandidate] = []
    for idx, cand in enumerate(evaluated):
        # Compare by position, not candidate_id: duplicate ids must not exempt
        # each other from dominance checks.
        if any(_dominates(other, cand) for j, other in enumerate(evaluated) if j != idx):
            continue
        frontier.append(cand)
    return sorted(frontier, key=lambda e: (-e.pass_rate, e.avg_cost_usd, e.p95_latency_ms, e.candidate.candidate_id))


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


def select_promotion_candidate(
    baseline: EvaluatedCandidate,
    candidates: list[EvaluatedCandidate],
    *,
    min_pass_gain: float = 0.05,
    max_cost_ratio: float = 1.05,
    allow_regressions: bool = False,
    zero_baseline_cost_allowance_usd: float = 0.0,
) -> dict[str, Any]:
    """Fail-closed promotion gate: returns approved winner or structured rejection reasons.

    Every candidate must cover exactly the baseline's frozen case set
    (missing/extra/duplicate cases reject), must not regress baseline-passing
    cases (unless allow_regressions), and must stay under the cost cap. A
    zero-cost baseline caps candidate avg cost at
    zero_baseline_cost_allowance_usd (default 0) instead of disabling the gate.
    """
    if isinstance(min_pass_gain, bool) or not isinstance(min_pass_gain, (int, float)) \
            or not math.isfinite(min_pass_gain) or min_pass_gain < 0:
        raise ValueError(f"min_pass_gain must be a finite number >= 0, got {min_pass_gain!r}")
    if isinstance(max_cost_ratio, bool) or not isinstance(max_cost_ratio, (int, float)) \
            or not math.isfinite(max_cost_ratio) or max_cost_ratio < 0:
        raise ValueError(f"max_cost_ratio must be a finite number >= 0, got {max_cost_ratio!r}")
    if type(allow_regressions) is not bool:
        raise ValueError(f"allow_regressions must be a bool, got {allow_regressions!r}")
    allowance = zero_baseline_cost_allowance_usd
    if isinstance(allowance, bool) or not isinstance(allowance, (int, float)) \
            or not math.isfinite(allowance) or allowance < 0:
        raise ValueError(
            f"zero_baseline_cost_allowance_usd must be a finite number >= 0, got {allowance!r}"
        )

    baseline_problems = _metrics_problems(baseline)
    baseline_case_set, baseline_coverage_problems = _verified_case_set(baseline) \
        if isinstance(baseline, EvaluatedCandidate) else (None, ["not_evaluated_candidate"])
    baseline_problems += baseline_coverage_problems
    if baseline_problems or baseline_case_set is None:
        raise ValueError(
            "baseline evaluation is not trustworthy enough to gate on: "
            + ",".join(sorted(set(baseline_problems)))
        )

    if baseline.avg_cost_usd > 0:
        cost_cap = baseline.avg_cost_usd * max_cost_ratio
    else:
        # Zero-cost baseline: no ratio to scale. Fail closed at the explicit
        # allowance (default 0) instead of an infinite cap.
        cost_cap = float(allowance)

    # Duplicate candidate ids (including collision with the baseline id) make
    # frontier/rejection bookkeeping ambiguous: reject every occurrence.
    id_counts: dict[str, int] = {}
    for ev in candidates:
        if isinstance(ev, EvaluatedCandidate) and isinstance(ev.candidate, SkillCandidate) \
                and isinstance(ev.candidate.candidate_id, str):
            id_counts[ev.candidate.candidate_id] = id_counts.get(ev.candidate.candidate_id, 0) + 1
    duplicate_ids = {cid for cid, n in id_counts.items() if n > 1}
    if baseline.candidate.candidate_id in id_counts:
        duplicate_ids.add(baseline.candidate.candidate_id)

    # Frontier over trustworthy records only; untrustworthy candidates are
    # rejected below regardless of dominance.
    trustworthy = [
        ev for ev in candidates
        if not _metrics_problems(ev) and _verified_case_set(ev)[0] is not None
        and ev.candidate.candidate_id not in duplicate_ids
    ]
    frontier = pareto_frontier([baseline, *trustworthy])
    frontier_ids = {e.candidate.candidate_id for e in frontier}

    eligible: list[EvaluatedCandidate] = []
    rejections: list[dict[str, Any]] = []
    for ev in candidates:
        cid = ev.candidate.candidate_id if isinstance(ev, EvaluatedCandidate) \
            and isinstance(ev.candidate, SkillCandidate) else repr(ev)
        reasons: list[str] = []

        metric_problems = _metrics_problems(ev)
        if metric_problems:
            reasons.append("invalid_metrics:" + ",".join(sorted(set(metric_problems))))
        case_set, coverage_problems = _verified_case_set(ev) \
            if isinstance(ev, EvaluatedCandidate) else (None, ["not_evaluated_candidate"])
        reasons.extend(coverage_problems)
        if isinstance(cid, str) and cid in duplicate_ids:
            reasons.append("duplicate_candidate_id")

        if case_set is not None and case_set != baseline_case_set:
            missing = sorted(baseline_case_set - case_set)
            extra = sorted(case_set - baseline_case_set)
            reasons.append(
                f"case_set_mismatch:missing={','.join(missing) or '-'};extra={','.join(extra) or '-'}"
            )

        if not reasons:
            # Only gate on numbers once the record itself is verified.
            if cid not in frontier_ids:
                reasons.append("pareto_dominated")
            if (ev.pass_rate - baseline.pass_rate) < min_pass_gain - 1e-9:
                reasons.append("insufficient_pass_gain")
            if ev.avg_cost_usd > cost_cap + 1e-12:
                reasons.append("cost_ratio_exceeded")
            regressed = sorted(baseline.passed_cases - ev.passed_cases)
            if not allow_regressions and regressed:
                reasons.append(f"regression_on_baseline_pass:{','.join(regressed)}")

        if reasons:
            rejections.append({"candidate_id": cid, "reasons": reasons})
        else:
            eligible.append(ev)

    if not eligible:
        return {
            "approved": False,
            "winner": None,
            "frontier_ids": sorted(frontier_ids),
            "rejections": rejections,
        }

    eligible.sort(key=lambda e: (-e.pass_rate, e.avg_cost_usd, e.p95_latency_ms, e.candidate.candidate_id))
    return {
        "approved": True,
        "winner": eligible[0],
        "frontier_ids": sorted(frontier_ids),
        "rejections": rejections,
    }


def render_pr_proposal(baseline: EvaluatedCandidate, winner: EvaluatedCandidate) -> str:
    """Render the PR proposal with the *actual* regression picture.

    Never claims zero regressions unconditionally: if the winner regressed any
    baseline-passing case (possible when approved with allow_regressions=True),
    the count and case ids are stated and explicit sign-off is required. If the
    two evaluations did not cover the same case set, that is flagged instead of
    presenting the numbers as comparable — coverage mismatch takes precedence
    over the regression count, so an unmeasured case is never reported as a
    regression.
    """
    gain_pp = (winner.pass_rate - baseline.pass_rate) * 100.0
    cost_delta = winner.avg_cost_usd - baseline.avg_cost_usd
    fixed = sorted(winner.passed_cases - baseline.passed_cases)
    regressed = sorted(baseline.passed_cases - winner.passed_cases)
    baseline_case_set, _ = _verified_case_set(baseline)
    winner_case_set, _ = _verified_case_set(winner)
    coverage_ok = (
        baseline_case_set is not None
        and winner_case_set is not None
        and baseline_case_set == winner_case_set
    )

    # Coverage decides first: when the case sets differ (or cannot be verified),
    # a baseline-passing case missing from the winner is unmeasured, not a
    # regression — report UNKNOWN rather than a regression count.
    if not coverage_ok:
        regression_line = (
            "- **Baseline regressions**: UNKNOWN — baseline and winner did not cover the same "
            "verified frozen case set; do not merge on these numbers"
        )
    elif regressed:
        regression_line = (
            f"- **Baseline regressions**: {len(regressed)} ({', '.join(regressed)}) "
            "— approved only under allow_regressions; requires explicit Xingbu / human sign-off"
        )
    else:
        regression_line = "- **Baseline regressions**: 0 (no baseline-passing case regressed on the shared frozen case set)"

    lines = [
        f"# Skill Evolution PR Proposal: `{winner.candidate.seat}` ({baseline.candidate.version} -> {winner.candidate.version})",
        "",
        f"- **Mutation**: {winner.candidate.mutation_note or 'reflective-patch'}",
        f"- **Pass rate**: {baseline.pass_rate*100:.1f}% -> **{winner.pass_rate*100:.1f}%** (+{gain_pp:.1f} pp)",
        f"- **Avg cost/case**: ${baseline.avg_cost_usd:.4f} -> **${winner.avg_cost_usd:.4f}** ({cost_delta:+.4f} USD)",
        f"- **P95 latency**: {baseline.p95_latency_ms}ms -> **{winner.p95_latency_ms}ms**",
        f"- **Newly fixed incident cases**: {', '.join(fixed) if fixed else 'none'}",
        regression_line,
    ]
    if not coverage_ok:
        lines.append(
            "- **Case-set coverage**: MISMATCH or unverifiable between baseline and winner "
            "(missing/extra/duplicate cases) — numbers are not directly comparable"
        )
    lines += [
        "",
        "Pending Xingbu / human approval before merging into live seat prompt.",
    ]
    return "\n".join(lines)
