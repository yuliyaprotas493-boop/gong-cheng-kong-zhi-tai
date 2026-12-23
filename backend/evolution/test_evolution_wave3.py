#!/usr/bin/env python3
"""Unit tests for bitemporal_lessons.py and gepa_pareto_evolver.py (Wave 3 / Step 5).

Includes step5 rework coverage for the异家族复审必修 items:
duplicate/missing/extra cases, zero-baseline cost gate, UTC timestamp
normalization + supersession inversion/branch rejection, honest regression
reporting, strict numeric validation, and supersession lineage scope.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bitemporal_lessons as bt  # noqa: E402
import gepa_pareto_evolver as gepa  # noqa: E402
from gepa_cases import (  # noqa: E402
    TestGepaAggregateRecomputeGate,
    TestGepaCaseSetGate,
    TestGepaProposalHonesty,
    TestGepaStrictNumerics,
    TestGepaZeroBaselineCost,
)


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
