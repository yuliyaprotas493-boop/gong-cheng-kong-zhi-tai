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
from typing import Any

if __package__:
    from .gepa_evaluation import (
        EvalOutcome,
        EvaluatedCandidate,
        EvaluatorFn,
        SkillCandidate,
        _metrics_problems,
        _verified_case_set,
        evaluate_candidate,
    )
else:
    from gepa_evaluation import (
        EvalOutcome,
        EvaluatedCandidate,
        EvaluatorFn,
        SkillCandidate,
        _metrics_problems,
        _verified_case_set,
        evaluate_candidate,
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
