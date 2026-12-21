#!/usr/bin/env python3
"""Unit tests for bitemporal_lessons.py and gepa_pareto_evolver.py (Wave 3 / Step 5).

Includes step5 rework coverage for the异家族复审必修 items:
duplicate/missing/extra cases, zero-baseline cost gate, UTC timestamp
normalization + supersession inversion/branch rejection, honest regression
reporting, strict numeric validation, and supersession lineage scope.
"""
from __future__ import annotations

import math
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bitemporal_lessons as bt  # noqa: E402
import gepa_pareto_evolver as gepa  # noqa: E402

CASES = ("C1", "C2", "C3", "C4")


def outcomes(spec: dict[str, tuple[bool, float, int]]) -> list[gepa.EvalOutcome]:
    return [gepa.EvalOutcome(cid, p, c, lat) for cid, (p, c, lat) in spec.items()]


def baseline_ev(cost: float = 0.10) -> gepa.EvaluatedCandidate:
    base_c = gepa.SkillCandidate("v1", "xingbu", "v1.0", "base prompt")
    return gepa.evaluate_candidate(base_c, lambda c: outcomes({
        "C1": (True, cost, 500), "C2": (False, cost, 500),
        "C3": (False, cost, 500), "C4": (True, cost, 500),
    }), expected_case_ids=CASES)


def candidate_ev(cid: str, spec: dict[str, tuple[bool, float, int]]) -> gepa.EvaluatedCandidate:
    cand = gepa.SkillCandidate(cid, "xingbu", "v2.0", "mutated prompt", parent_id="v1")
    return gepa.evaluate_candidate(cand, lambda c: outcomes(spec))


class TestEvolutionWave3(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = bt.open_lessons_db(Path(self.tmp.name) / "lessons.sqlite3")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_bitemporal_supersession_and_point_in_time_query(self) -> None:
        l1 = bt.record_lesson(
            self.conn,
            seat="gongbu-1",
            category="fake_green",
            symptom="unittest skipped marked PASS",
            fix_rule="Treat skipped tests as warn",
            valid_from_utc="2026-12-01T00:00:00Z",
            recorded_at_utc="2026-12-01T01:00:00Z",
        )
        l2 = bt.record_lesson(
            self.conn,
            seat="gongbu-1",
            category="fake_green",
            symptom="warn allowed fake green through",
            fix_rule="Fail-closed: skipped tests MUST return FAIL",
            supersedes_lesson_id=l1,
            valid_from_utc="2026-12-15T00:00:00Z",
            recorded_at_utc="2026-12-15T01:00:00Z",
        )

        # Current active view sees only l2
        now_rows = bt.query_lessons(self.conn, seat="gongbu-1", as_of_valid_utc="2026-12-20T00:00:00Z", as_of_recorded_utc="2026-12-20T00:00:00Z")
        self.assertEqual([r["lesson_id"] for r in now_rows], [l2])

        # Historical point-in-time view on Dec 10 still accurately sees l1
        old_rows = bt.query_lessons(self.conn, seat="gongbu-1", as_of_valid_utc="2026-12-10T00:00:00Z", as_of_recorded_utc="2026-12-10T00:00:00Z")
        self.assertEqual([r["lesson_id"] for r in old_rows], [l1])

    def test_gepa_pareto_frontier_and_fail_closed_promotion_gate(self) -> None:
        base_c = gepa.SkillCandidate("v1", "xingbu", "v1.0", "base prompt")
        bloated_c = gepa.SkillCandidate("v2-bloat", "xingbu", "v2.0", "huge prompt", parent_id="v1")
        regress_c = gepa.SkillCandidate("v2-regress", "xingbu", "v2.1", "regressed prompt", parent_id="v1")
        winner_c = gepa.SkillCandidate("v2-win", "xingbu", "v2.2", "tight reflective prompt", parent_id="v1", mutation_note="add O_NOFOLLOW rule")

        def eval_map(c: gepa.SkillCandidate) -> list[gepa.EvalOutcome]:
            if c.candidate_id == "v1":
                return [
                    gepa.EvalOutcome("C1", True, 0.10, 500),
                    gepa.EvalOutcome("C2", False, 0.10, 500),
                    gepa.EvalOutcome("C3", False, 0.10, 500),
                    gepa.EvalOutcome("C4", True, 0.10, 500),
                ]
            if c.candidate_id == "v2-bloat":
                # Passes 4/4, but triples cost ($0.30 vs $0.10) -> must be blocked by cost_ratio_exceeded
                return [gepa.EvalOutcome(f"C{i}", True, 0.30, 900) for i in range(1, 5)]
            if c.candidate_id == "v2-regress":
                # Passes 3/4 at same cost, but breaks C1 (which baseline passed!) -> must be blocked
                return [
                    gepa.EvalOutcome("C1", False, 0.10, 480),
                    gepa.EvalOutcome("C2", True, 0.10, 480),
                    gepa.EvalOutcome("C3", True, 0.10, 480),
                    gepa.EvalOutcome("C4", True, 0.10, 480),
                ]
            # v2-win: passes 4/4 at $0.09 and 450ms (dominates baseline & regress, within cost cap)
            return [gepa.EvalOutcome(f"C{i}", True, 0.09, 450) for i in range(1, 5)]

        base_ev = gepa.evaluate_candidate(base_c, eval_map)
        cands_ev = [gepa.evaluate_candidate(c, eval_map) for c in (bloated_c, regress_c, winner_c)]

        decision = gepa.select_promotion_candidate(base_ev, cands_ev, min_pass_gain=0.05, max_cost_ratio=1.05)
        self.assertTrue(decision["approved"])
        self.assertEqual(decision["winner"].candidate.candidate_id, "v2-win")
        rej_map = {r["candidate_id"]: r["reasons"] for r in decision["rejections"]}
        self.assertIn("cost_ratio_exceeded", rej_map["v2-bloat"])
        self.assertTrue(any(r.startswith("regression_on_baseline_pass:C1") for r in rej_map["v2-regress"]))

        pr_md = gepa.render_pr_proposal(base_ev, decision["winner"])
        self.assertIn("50.0% -> **100.0%**", pr_md)
        self.assertIn("Baseline regressions**: 0", pr_md)


class TestGepaCaseSetGate(unittest.TestCase):
    """必修1: duplicate case_id rejected; candidate must cover the frozen set."""

    def test_duplicate_case_id_rejected_even_when_one_passes(self) -> None:
        cand = gepa.SkillCandidate("v2", "xingbu", "v2.0", "p")
        dup = [
            gepa.EvalOutcome("C1", True, 0.1, 100),
            gepa.EvalOutcome("C1", False, 0.1, 100),  # fail must not be masked by the pass
            gepa.EvalOutcome("C2", True, 0.1, 100),
        ]
        with self.assertRaisesRegex(ValueError, "duplicate case_id"):
            gepa.evaluate_candidate(cand, lambda c: dup)

    def test_expected_case_ids_missing_and_extra_rejected(self) -> None:
        cand = gepa.SkillCandidate("v2", "xingbu", "v2.0", "p")
        missing = [gepa.EvalOutcome(cid, True, 0.1, 100) for cid in ("C1", "C2", "C3")]
        with self.assertRaisesRegex(ValueError, "missing=C4"):
            gepa.evaluate_candidate(cand, lambda c: missing, expected_case_ids=CASES)
        extra = [gepa.EvalOutcome(cid, True, 0.1, 100) for cid in (*CASES, "C9")]
        with self.assertRaisesRegex(ValueError, "extra=C9"):
            gepa.evaluate_candidate(cand, lambda c: extra, expected_case_ids=CASES)
        with self.assertRaisesRegex(ValueError, "duplicates"):
            gepa.evaluate_candidate(cand, lambda c: extra, expected_case_ids=("C1", "C1"))

    def test_gate_rejects_missing_and_extra_cases(self) -> None:
        base = baseline_ev()
        missing = candidate_ev("v2-missing", {
            "C1": (True, 0.09, 450), "C2": (True, 0.09, 450), "C4": (True, 0.09, 450),
        })  # 3/3 pass but C3 never evaluated
        extra = candidate_ev("v2-extra", {
            "C1": (True, 0.09, 450), "C2": (True, 0.09, 450), "C3": (True, 0.09, 450),
            "C4": (True, 0.09, 450), "C9": (True, 0.09, 450),
        })
        decision = gepa.select_promotion_candidate(base, [missing, extra])
        self.assertFalse(decision["approved"])
        rej = {r["candidate_id"]: r["reasons"] for r in decision["rejections"]}
        self.assertTrue(any(r.startswith("case_set_mismatch:missing=C3") for r in rej["v2-missing"]))
        self.assertTrue(any("extra=C9" in r for r in rej["v2-extra"]))

    def test_gate_rejects_handbuilt_inconsistent_records(self) -> None:
        base = baseline_ev()
        cand = gepa.SkillCandidate("v2-fake", "xingbu", "v2.0", "p", parent_id="v1")
        # passed_cases claims 4/4 but raw outcomes show C1 failed.
        fake = gepa.EvaluatedCandidate(
            candidate=cand, pass_rate=1.0, avg_cost_usd=0.09, p95_latency_ms=450,
            passed_cases=frozenset(CASES),
            outcomes=tuple(outcomes({
                "C1": (False, 0.09, 450), "C2": (True, 0.09, 450),
                "C3": (True, 0.09, 450), "C4": (True, 0.09, 450),
            })),
            case_ids=frozenset(CASES),
        )
        # No outcomes and no case_ids: coverage unverifiable.
        unverifiable = gepa.EvaluatedCandidate(
            candidate=gepa.SkillCandidate("v2-blind", "xingbu", "v2.0", "p"),
            pass_rate=1.0, avg_cost_usd=0.0, p95_latency_ms=1,
            passed_cases=frozenset(CASES),
        )
        # Duplicate outcomes smuggled past evaluate_candidate.
        dup = gepa.EvaluatedCandidate(
            candidate=gepa.SkillCandidate("v2-dup", "xingbu", "v2.0", "p"),
            pass_rate=1.0, avg_cost_usd=0.09, p95_latency_ms=450,
            passed_cases=frozenset(CASES),
            outcomes=(gepa.EvalOutcome("C1", True, 0.09, 450),
                      gepa.EvalOutcome("C1", False, 0.09, 450),
                      gepa.EvalOutcome("C2", True, 0.09, 450),
                      gepa.EvalOutcome("C3", True, 0.09, 450),
                      gepa.EvalOutcome("C4", True, 0.09, 450)),
            case_ids=frozenset(CASES),
        )
        decision = gepa.select_promotion_candidate(base, [fake, unverifiable, dup])
        self.assertFalse(decision["approved"])
        rej = {r["candidate_id"]: r["reasons"] for r in decision["rejections"]}
        self.assertIn("passed_cases_disagree_with_outcomes", rej["v2-fake"])
        self.assertIn("case_coverage_unverifiable", rej["v2-blind"])
        self.assertTrue(any(r.startswith("duplicate_case_id:C1") for r in rej["v2-dup"]))

    def test_gate_rejects_duplicate_candidate_ids(self) -> None:
        base = baseline_ev()
        spec = {cid: (True, 0.09, 450) for cid in CASES}
        a = candidate_ev("v2-same", spec)
        b = candidate_ev("v2-same", spec)
        decision = gepa.select_promotion_candidate(base, [a, b])
        self.assertFalse(decision["approved"])
        self.assertEqual(len(decision["rejections"]), 2)
        for r in decision["rejections"]:
            self.assertIn("duplicate_candidate_id", r["reasons"])
        # Collision with the baseline id is also a duplicate.
        clash = candidate_ev("v1", spec)
        decision2 = gepa.select_promotion_candidate(base, [clash])
        self.assertFalse(decision2["approved"])
        self.assertIn("duplicate_candidate_id", decision2["rejections"][0]["reasons"])

    def test_untrustworthy_baseline_raises(self) -> None:
        bad_base = gepa.EvaluatedCandidate(
            candidate=gepa.SkillCandidate("v1", "xingbu", "v1.0", "p"),
            pass_rate=0.5, avg_cost_usd=float("nan"), p95_latency_ms=500,
            passed_cases=frozenset({"C1"}), case_ids=frozenset(CASES),
        )
        good = candidate_ev("v2", {cid: (True, 0.09, 450) for cid in CASES})
        with self.assertRaisesRegex(ValueError, "baseline"):
            gepa.select_promotion_candidate(bad_base, [good])


class TestGepaAggregateRecomputeGate(unittest.TestCase):
    """复核必修1: pass_rate/avg_cost_usd/p95_latency_ms recomputed from outcomes."""

    def _handbuilt(self, cid, spec, *, pass_rate, avg_cost_usd, p95_latency_ms):
        return gepa.EvaluatedCandidate(
            candidate=gepa.SkillCandidate(cid, "xingbu", "v2.0", "p", parent_id="v1"),
            pass_rate=pass_rate, avg_cost_usd=avg_cost_usd, p95_latency_ms=p95_latency_ms,
            passed_cases=frozenset(c for c, (p, _cost, _lat) in spec.items() if p),
            outcomes=tuple(outcomes(spec)),
            case_ids=frozenset(spec),
        )

    def test_declared_low_cost_over_expensive_outcomes_rejected(self) -> None:
        base = baseline_ev()  # avg cost 0.10, cap 0.105
        # Raw outcomes cost 5.00/case but the summary declares 0.09: without
        # recomputation this would slip under the cost cap and be approved.
        liar = self._handbuilt(
            "v2-cost-liar", {cid: (True, 5.00, 450) for cid in CASES},
            pass_rate=1.0, avg_cost_usd=0.09, p95_latency_ms=450)
        decision = gepa.select_promotion_candidate(base, [liar])
        self.assertFalse(decision["approved"])
        self.assertIn("avg_cost_disagrees_with_outcomes",
                      decision["rejections"][0]["reasons"])

    def test_pass_rate_and_p95_lies_rejected(self) -> None:
        base = baseline_ev()
        rate_liar = self._handbuilt(
            "v2-rate-liar",
            {"C1": (True, 0.09, 450), "C2": (True, 0.09, 450),
             "C3": (False, 0.09, 450), "C4": (True, 0.09, 450)},
            pass_rate=1.0, avg_cost_usd=0.09, p95_latency_ms=450)  # true rate 0.75
        p95_liar = self._handbuilt(
            "v2-p95-liar", {cid: (True, 0.09, 9000) for cid in CASES},
            pass_rate=1.0, avg_cost_usd=0.09, p95_latency_ms=450)  # true p95 9000
        decision = gepa.select_promotion_candidate(base, [rate_liar, p95_liar])
        self.assertFalse(decision["approved"])
        rej = {r["candidate_id"]: r["reasons"] for r in decision["rejections"]}
        self.assertIn("pass_rate_disagrees_with_outcomes", rej["v2-rate-liar"])
        self.assertIn("p95_latency_disagrees_with_outcomes", rej["v2-p95-liar"])

    def test_no_outcomes_aggregates_unverifiable_rejected(self) -> None:
        base = baseline_ev()
        # Plausible summary + declared coverage but no raw outcomes to verify
        # the aggregates against: fail closed.
        blind = gepa.EvaluatedCandidate(
            candidate=gepa.SkillCandidate("v2-blind", "xingbu", "v2.0", "p"),
            pass_rate=1.0, avg_cost_usd=0.0, p95_latency_ms=1,
            passed_cases=frozenset(CASES), case_ids=frozenset(CASES),
        )
        decision = gepa.select_promotion_candidate(base, [blind])
        self.assertFalse(decision["approved"])
        self.assertIn("aggregates_unverifiable_no_outcomes",
                      decision["rejections"][0]["reasons"])

    def test_lying_baseline_aggregates_raise(self) -> None:
        bad_base = self._handbuilt(
            "v1",
            {"C1": (True, 5.00, 500), "C2": (False, 5.00, 500),
             "C3": (False, 5.00, 500), "C4": (True, 5.00, 500)},
            pass_rate=0.5, avg_cost_usd=0.10, p95_latency_ms=500)  # true avg 5.00
        good = candidate_ev("v2", {cid: (True, 0.09, 450) for cid in CASES})
        with self.assertRaisesRegex(ValueError, "avg_cost_disagrees_with_outcomes"):
            gepa.select_promotion_candidate(bad_base, [good])

    def test_consistent_handbuilt_record_still_promotable(self) -> None:
        base = baseline_ev()
        honest = self._handbuilt(
            "v2-honest", {cid: (True, 0.09, 450) for cid in CASES},
            pass_rate=1.0, avg_cost_usd=0.09, p95_latency_ms=450)
        decision = gepa.select_promotion_candidate(base, [honest])
        self.assertTrue(decision["approved"])
        self.assertEqual(decision["winner"].candidate.candidate_id, "v2-honest")


class TestGepaZeroBaselineCost(unittest.TestCase):
    """必修2: zero-cost baseline must not bypass the cost gate."""

    def test_zero_baseline_blocks_any_positive_cost(self) -> None:
        base = baseline_ev(cost=0.0)
        pricey = candidate_ev("v2-pricey", {cid: (True, 5.00, 450) for cid in CASES})
        decision = gepa.select_promotion_candidate(base, [pricey])
        self.assertFalse(decision["approved"])
        self.assertIn("cost_ratio_exceeded", decision["rejections"][0]["reasons"])

    def test_zero_baseline_allows_zero_cost_winner(self) -> None:
        base = baseline_ev(cost=0.0)
        free = candidate_ev("v2-free", {cid: (True, 0.0, 450) for cid in CASES})
        decision = gepa.select_promotion_candidate(base, [free])
        self.assertTrue(decision["approved"])
        self.assertEqual(decision["winner"].candidate.candidate_id, "v2-free")

    def test_zero_baseline_explicit_allowance(self) -> None:
        base = baseline_ev(cost=0.0)
        cheap = candidate_ev("v2-cheap", {cid: (True, 0.02, 450) for cid in CASES})
        ok = gepa.select_promotion_candidate(
            base, [cheap], zero_baseline_cost_allowance_usd=0.05)
        self.assertTrue(ok["approved"])
        over = gepa.select_promotion_candidate(
            base, [cheap], zero_baseline_cost_allowance_usd=0.01)
        self.assertFalse(over["approved"])
        with self.assertRaises(ValueError):
            gepa.select_promotion_candidate(base, [cheap], zero_baseline_cost_allowance_usd=-1)


class TestGepaStrictNumerics(unittest.TestCase):
    """接生产: no silent clamping of negative/NaN/bool/str metrics."""

    def _eval_one(self, outcome: gepa.EvalOutcome) -> None:
        cand = gepa.SkillCandidate("v2", "xingbu", "v2.0", "p")
        gepa.evaluate_candidate(cand, lambda c: [outcome])

    def test_invalid_outcomes_rejected(self) -> None:
        bad = [
            gepa.EvalOutcome("C1", True, -0.01, 100),          # negative cost
            gepa.EvalOutcome("C1", True, math.nan, 100),       # NaN cost
            gepa.EvalOutcome("C1", True, math.inf, 100),       # Inf cost
            gepa.EvalOutcome("C1", True, True, 100),           # bool cost
            gepa.EvalOutcome("C1", True, "0.10", 100),         # str cost
            gepa.EvalOutcome("C1", True, 0.10, -1),            # negative latency
            gepa.EvalOutcome("C1", True, 0.10, 100.0),         # float latency
            gepa.EvalOutcome("C1", True, 0.10, True),          # bool latency
            gepa.EvalOutcome("C1", 1, 0.10, 100),              # non-bool passed
            gepa.EvalOutcome("C1", "yes", 0.10, 100),          # str passed
            gepa.EvalOutcome("", True, 0.10, 100),             # empty case_id
            gepa.EvalOutcome(" C1 ", True, 0.10, 100),         # padded case_id
        ]
        for outcome in bad:
            with self.subTest(outcome=outcome):
                with self.assertRaises(ValueError):
                    self._eval_one(outcome)

    def test_gate_rejects_nan_cost_candidate(self) -> None:
        base = baseline_ev()
        cand = gepa.SkillCandidate("v2-nan", "xingbu", "v2.0", "p")
        nan_ev = gepa.EvaluatedCandidate(
            candidate=cand, pass_rate=1.0, avg_cost_usd=math.nan, p95_latency_ms=450,
            passed_cases=frozenset(CASES), case_ids=frozenset(CASES),
        )
        decision = gepa.select_promotion_candidate(base, [nan_ev])
        self.assertFalse(decision["approved"])
        self.assertTrue(any(r.startswith("invalid_metrics") for r in decision["rejections"][0]["reasons"]))

    def test_invalid_gate_params_rejected(self) -> None:
        base = baseline_ev()
        good = candidate_ev("v2", {cid: (True, 0.09, 450) for cid in CASES})
        for kwargs in ({"min_pass_gain": -0.1}, {"min_pass_gain": math.nan},
                       {"max_cost_ratio": math.inf}, {"allow_regressions": "yes"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    gepa.select_promotion_candidate(base, [good], **kwargs)


class TestGepaProposalHonesty(unittest.TestCase):
    """必修4: proposal must not unconditionally claim zero regressions."""

    def test_allow_regressions_proposal_states_actual_regressions(self) -> None:
        base = baseline_ev()  # passes C1, C4
        regressor = candidate_ev("v2-regress", {
            "C1": (False, 0.09, 450), "C2": (True, 0.09, 450),
            "C3": (True, 0.09, 450), "C4": (True, 0.09, 450),
        })
        decision = gepa.select_promotion_candidate(base, [regressor], allow_regressions=True)
        self.assertTrue(decision["approved"])
        pr_md = gepa.render_pr_proposal(base, decision["winner"])
        self.assertIn("Baseline regressions**: 1 (C1)", pr_md)
        self.assertNotIn("Baseline regressions**: 0", pr_md)
        self.assertIn("allow_regressions", pr_md)

    def test_proposal_flags_case_set_mismatch(self) -> None:
        base = baseline_ev()
        partial = candidate_ev("v2-partial", {
            "C1": (True, 0.09, 450), "C2": (True, 0.09, 450), "C4": (True, 0.09, 450),
        })
        pr_md = gepa.render_pr_proposal(base, partial)
        self.assertIn("UNKNOWN", pr_md)
        self.assertIn("MISMATCH", pr_md)
        self.assertNotIn("Baseline regressions**: 0", pr_md)

    def test_proposal_coverage_mismatch_is_unknown_not_regression(self) -> None:
        """复核必修2: winner漏测基线曾通过的 case 时写 UNKNOWN，不报回归。"""
        base = baseline_ev()  # passes C1, C4
        # Winner never measured C1: the set difference alone must not be
        # reported as an actual regression on C1.
        partial = candidate_ev("v2-partial", {
            "C2": (True, 0.09, 450), "C3": (True, 0.09, 450), "C4": (True, 0.09, 450),
        })
        pr_md = gepa.render_pr_proposal(base, partial)
        self.assertIn("Baseline regressions**: UNKNOWN", pr_md)
        self.assertIn("MISMATCH", pr_md)
        self.assertNotIn("Baseline regressions**: 1", pr_md)
        self.assertNotIn("(C1)", pr_md)
        self.assertNotIn("allow_regressions", pr_md)
        # Unverifiable winner coverage (no raw outcomes) is likewise UNKNOWN,
        # even though its declared passed_cases omit baseline-passing C1.
        blind = gepa.EvaluatedCandidate(
            candidate=gepa.SkillCandidate("v2-blind", "xingbu", "v2.0", "p"),
            pass_rate=0.25, avg_cost_usd=0.09, p95_latency_ms=450,
            passed_cases=frozenset({"C4"}), case_ids=frozenset(CASES),
        )
        pr_md2 = gepa.render_pr_proposal(base, blind)
        self.assertIn("Baseline regressions**: UNKNOWN", pr_md2)
        self.assertNotIn("Baseline regressions**: 1", pr_md2)


class TestBitemporalTimestamps(unittest.TestCase):
    """必修3: unified UTC validation/normalization."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = bt.open_lessons_db(Path(self.tmp.name) / "lessons.sqlite3")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _record(self, **kw) -> str:
        args = dict(seat="gongbu-1", category="fake_green", symptom="s", fix_rule="r")
        args.update(kw)
        return bt.record_lesson(self.conn, **args)

    def test_offset_timestamps_normalized_to_utc(self) -> None:
        lid = self._record(
            valid_from_utc="2026-12-01T08:00:00+08:00",   # = 2026-12-01T00:00:00Z
            recorded_at_utc="2026-12-01T09:30:00.5+08:00",  # = 01:30:00.500Z
        )
        rows = bt.query_lessons(
            self.conn, seat="gongbu-1",
            as_of_valid_utc="2026-12-01T00:00:00Z",
            as_of_recorded_utc="2026-12-02T00:00:00Z",
        )
        self.assertEqual([r["lesson_id"] for r in rows], [lid])
        self.assertEqual(rows[0]["valid_from_utc"], "2026-12-01T00:00:00.000Z")
        self.assertEqual(rows[0]["recorded_at_utc"], "2026-12-01T01:30:00.500Z")
        # Query bounds in offset form normalize the same way.
        rows2 = bt.query_lessons(
            self.conn, seat="gongbu-1",
            as_of_valid_utc="2026-12-01T07:59:59+08:00",  # before valid_from
            as_of_recorded_utc="2026-12-02T00:00:00Z",
        )
        self.assertEqual(rows2, [])

    def test_invalid_timestamps_rejected(self) -> None:
        bad = [
            "2026-12-01T00:00:00",          # naive, no timezone
            "2026-12-01",                   # date only
            "2026-12-01 00:00:00Z",         # space separator
            "2026-12-01T00:00:00.123456Z",  # sub-millisecond
            "2026-13-01T00:00:00Z",         # impossible month
            "2026-12-01T25:00:00Z",         # impossible hour
            "not-a-time",
            "",
            1234567890,                     # non-string
            None.__class__,                 # non-string type object
        ]
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self._record(valid_from_utc=value)
                with self.assertRaises(ValueError):
                    bt.query_lessons(self.conn, as_of_valid_utc=value)
        # Nothing was stored by the rejected writes.
        self.assertEqual(bt.query_lessons(self.conn), [])


class TestBitemporalSupersessionGate(unittest.TestCase):
    """必修3 + 接生产 lineage: inversion / duplicate branch / cross-lineage."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = bt.open_lessons_db(Path(self.tmp.name) / "lessons.sqlite3")
        self.l1 = bt.record_lesson(
            self.conn, seat="gongbu-1", category="fake_green",
            symptom="s1", fix_rule="r1",
            valid_from_utc="2026-12-01T00:00:00Z",
            recorded_at_utc="2026-12-01T01:00:00Z",
        )

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _supersede(self, **kw) -> str:
        args = dict(
            seat="gongbu-1", category="fake_green", symptom="s2", fix_rule="r2",
            supersedes_lesson_id=self.l1,
            valid_from_utc="2026-12-15T00:00:00Z",
            recorded_at_utc="2026-12-15T01:00:00Z",
        )
        args.update(kw)
        return bt.record_lesson(self.conn, **args)

    def _row(self, lesson_id: str) -> dict:
        return dict(self.conn.execute(
            "SELECT * FROM bitemporal_lessons WHERE lesson_id = ?", (lesson_id,)).fetchone())

    def _count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM bitemporal_lessons").fetchone()[0]

    def test_inverted_or_equal_valid_from_rejected_and_unchanged(self) -> None:
        for vfrom in ("2026-11-30T23:59:59Z", "2026-12-01T00:00:00Z"):
            with self.subTest(vfrom=vfrom):
                with self.assertRaisesRegex(ValueError, "valid_from_utc"):
                    self._supersede(valid_from_utc=vfrom)
        self.assertEqual(self._count(), 1)
        self.assertIsNone(self._row(self.l1)["valid_to_utc"])

    def test_recorded_at_not_after_old_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "recorded_at_utc"):
            self._supersede(recorded_at_utc="2026-12-01T01:00:00Z")  # equal to old
        with self.assertRaisesRegex(ValueError, "recorded_at_utc"):
            self._supersede(recorded_at_utc="2026-12-01T00:30:00Z")  # before old
        self.assertEqual(self._count(), 1)
        self.assertIsNone(self._row(self.l1)["superseded_at_utc"])

    def test_duplicate_supersession_branch_rejected(self) -> None:
        l2 = self._supersede()
        with self.assertRaisesRegex(ValueError, "already superseded"):
            self._supersede(
                valid_from_utc="2026-12-20T00:00:00Z",
                recorded_at_utc="2026-12-20T01:00:00Z",
            )
        self.assertEqual(self._count(), 2)
        self.assertEqual(self._row(self.l1)["valid_to_utc"], "2026-12-15T00:00:00.000Z")
        # The legitimate successor can itself be superseded (chain continues).
        l3 = bt.record_lesson(
            self.conn, seat="gongbu-1", category="fake_green",
            symptom="s3", fix_rule="r3", supersedes_lesson_id=l2,
            valid_from_utc="2026-12-20T00:00:00Z",
            recorded_at_utc="2026-12-20T01:00:00Z",
        )
        rows = bt.query_lessons(
            self.conn, seat="gongbu-1",
            as_of_valid_utc="2026-12-25T00:00:00Z",
            as_of_recorded_utc="2026-12-25T00:00:00Z",
        )
        self.assertEqual([r["lesson_id"] for r in rows], [l3])

    def test_cross_seat_or_category_lineage_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "lineage"):
            self._supersede(seat="xingbu-1")
        with self.assertRaisesRegex(ValueError, "lineage"):
            self._supersede(category="cost_bloat")
        self.assertEqual(self._count(), 1)
        self.assertIsNone(self._row(self.l1)["valid_to_utc"])

    def test_self_supersession_and_unknown_target_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "itself"):
            bt.record_lesson(
                self.conn, seat="gongbu-1", category="fake_green",
                symptom="s", fix_rule="r", lesson_id="les-self",
                supersedes_lesson_id="les-self",
                valid_from_utc="2026-12-15T00:00:00Z",
                recorded_at_utc="2026-12-15T01:00:00Z",
            )
        with self.assertRaises(KeyError):
            self._supersede(supersedes_lesson_id="les-missing")
        self.assertEqual(self._count(), 1)

    def test_duplicate_lesson_id_rejected_cleanly(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate lesson_id"):
            bt.record_lesson(
                self.conn, seat="gongbu-1", category="fake_green",
                symptom="s", fix_rule="r", lesson_id=self.l1,
                valid_from_utc="2026-12-15T00:00:00Z",
                recorded_at_utc="2026-12-15T01:00:00Z",
            )
        self.assertEqual(self._count(), 1)

    def test_rapid_default_timestamp_supersession_not_falsely_rejected(self) -> None:
        # Record + immediately supersede with defaulted timestamps: same-ms
        # collision must bump, not reject a legitimate rapid correction.
        l1 = bt.record_lesson(
            self.conn, seat="hubu-1", category="ledger",
            symptom="s1", fix_rule="r1",
        )
        l2 = bt.record_lesson(
            self.conn, seat="hubu-1", category="ledger",
            symptom="s2", fix_rule="r2", supersedes_lesson_id=l1,
        )
        # A bumped record becomes visible 1ms later; query past that instant.
        rows = bt.query_lessons(
            self.conn, seat="hubu-1",
            as_of_valid_utc="2999-01-01T00:00:00Z",
            as_of_recorded_utc="2999-01-01T00:00:00Z",
        )
        self.assertEqual([r["lesson_id"] for r in rows], [l2])
        old = self._row(l1)
        self.assertGreater(old["superseded_at_utc"], old["recorded_at_utc"])
        self.assertGreater(old["valid_to_utc"], old["valid_from_utc"])

    def test_field_type_validation(self) -> None:
        for kw in ({"seat": ""}, {"seat": 123}, {"category": " "},
                   {"fix_rule": None}, {"symptom": 42}, {"evidence_ref": 7}):
            with self.subTest(kw=kw):
                args = dict(seat="gongbu-1", category="fake_green",
                            symptom="s", fix_rule="r")
                args.update(kw)
                with self.assertRaises(ValueError):
                    bt.record_lesson(self.conn, **args)
        self.assertEqual(self._count(), 1)


if __name__ == "__main__":
    unittest.main()
