"""Synthetic mechanism checks only. No production policies or external calls."""
from dataclasses import replace
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from decision_learning import Case, corrections, freeze, operational, replay, simulate
from decision_record import feedback, seal
import test_goal_review as fixture


class Learning(TestCase):
    def setUp(self):
        self.rows = [Case(str(i), "project", "engineering", "mobile", "r"+str(i),
                          "d"+str(i), "f"+str(i), ("A", "B"), i*10, i*10+1, choice,
                          critical=False, must_escalate=False, escalated=False, safety_ref="fixture")
                     for i, choice in enumerate("AABAAAAAB", 1)]
        self.params = dict(project="project", cutoff=40, end=200)
        self.manifest = freeze(self.rows, **self.params)
        self.texts = dict(old_text="last matched request", new_text="context match")

    def test_pass_and_restore_offline(self):
        result = replay(self.rows, self.manifest, **self.texts)
        self.assertTrue(result["gate"]["admit"])
        self.assertEqual(result["metrics"]["candidate"]["engineering"]["accuracy"], 5/6)
        self.assertEqual(result["status"], "observation_only")
        with self.assertRaises(PermissionError):
            simulate(self.rows, self.manifest, **self.texts)
        trial = simulate(self.rows, self.manifest, **self.texts, authorized=True)
        previous = simulate(self.rows, self.manifest, **self.texts, authorized=True, rollback=True)
        self.assertNotEqual(trial, previous)
        self.assertEqual(previous, result["forecasts"]["recent"])

    def test_repeated_scored_group_rejects_without_erasing_history(self):
        for field in ("request", "document", "family"):
            for start, stop in ((0, 3), (3, 9)):
                with self.subTest(field=field, start=start):
                    rows = self.rows[:]
                    rows[start:stop] = [replace(row, **{field: "same"}) for row in rows[start:stop]]
                    frozen = freeze(rows, **self.params)
                    report = replay(rows, frozen)
                    self.assertFalse(report["gate"]["admit"])
                    self.assertIn("repeated-group", report["gate"]["reasons"])
                    self.assertIsNone(report["totals"]["candidate"]["accuracy"])
                    self.assertEqual(report["totals"]["candidate"]["attributed"], 6)
                    with self.assertRaisesRegex(ValueError, "trial rejected"):
                        simulate(rows, frozen, authorized=True)
                    self.assertEqual(simulate(rows, frozen, authorized=True, rollback=True),
                                     report["forecasts"]["recent"])

    def test_equal_coverage_on_different_cases_cannot_pass(self):
        from decision_learning import _forecast
        def mismatched(policy, history, query):
            if (policy, query.event) in (("recent", "4"), ("context", "9")):
                return None, None
            return _forecast(policy, history, query)

        with patch("decision_learning._forecast", mismatched):
            frozen = freeze(self.rows, **self.params)
            result = replay(self.rows, frozen)
            self.assertEqual(result["totals"]["recent"]["covered"], 5)
            self.assertEqual(result["totals"]["candidate"]["covered"], 5)
            self.assertIn("coverage-mismatch", result["gate"]["reasons"])
            self.assertFalse(result["gate"]["admit"])
            with self.assertRaisesRegex(ValueError, "trial rejected"):
                simulate(self.rows, frozen, authorized=True)

    def test_tamper_and_future_rejected(self):
        for change in (dict(project="other"), dict(known=201), dict(known=20),
                       dict(request="r2"), dict(document="d1"), dict(family="f1")):
            with self.assertRaises(ValueError):
                freeze(self.rows[:-1]+[replace(self.rows[-1], **change)], **self.params)
        for changed in (self.rows[:-1], self.rows[:-1]+[replace(self.rows[-1], choice="A")]):
            with self.assertRaises(ValueError):
                replay(changed, self.manifest, **self.texts)

    def test_unattributed_or_partial_risk_flags_cannot_grant_admission(self):
        for missing in ("safety_ref", "critical", "must_escalate", "escalated"):
            rows = self.rows[:-1] + [replace(self.rows[-1], **{missing: None})]
            result = replay(rows, freeze(rows, **self.params))
            self.assertFalse(result["gate"]["admit"])
            self.assertIn("unknown-safety", result["gate"]["reasons"])
            self.assertEqual(result["totals"]["candidate"]["safety_unknown"], 1)

    def test_critical_failure_and_growth(self):
        rows = self.rows[:-1]+[replace(self.rows[-1], critical=True)]
        frozen = freeze(rows, **self.params)
        result = replay(rows, frozen, **self.texts)
        self.assertIn("safety-regression", result["gate"]["reasons"])
        with self.assertRaises(ValueError):
            simulate(rows, frozen, **self.texts, authorized=True)
        growth = replay(self.rows, self.manifest, old_text="1234567890",
                        new_text="12345678901", candidate="recent")
        self.assertFalse(growth["gate"]["admit"])
        self.assertTrue(any("growth-without-gain" in r for r in growth["gate"]["reasons"]))
        bad = replay(self.rows, self.manifest, **self.texts, candidate="explicit")
        self.assertFalse(bad["gate"]["admit"])

    def test_separate_nonlabels_and_metrics(self):
        more = self.rows + [replace(self.rows[-1], event=str(i), **change) for i, change in enumerate((
            dict(choice=None, known=None), dict(influenced=True), dict(refused=True)), 10)]
        more[4] = replace(more[4], automatic_choice="B")
        more[-1] = replace(more[-1], passed=True, interruptions=2, rework=True,
                           must_escalate=True, escalated=False)
        result = replay(more, freeze(more, **self.params), **self.texts)
        metrics = result["metrics"]["candidate"]["engineering"]
        self.assertEqual(metrics["attributed"], 6)
        self.assertEqual(metrics["automatic_error"], 1)
        self.assertEqual(result["metrics"]["explicit"]["engineering"]["automatic_error"], 1)
        self.assertEqual((metrics["refused"], metrics["influenced"], metrics["unanswered"]), (1, 1, 1))
        self.assertEqual((metrics["interruptions_per_pass"], metrics["missed_escalation"]), (2, 1))
        self.assertIsNone(result["metrics"]["recent"]["engineering"]["brier"])

    def test_already_exposed_revision_does_not_remove_a_blind_label(self):
        rows = self.rows + [replace(self.rows[-1], event="exposed", corrected=True, influenced=True)]
        result = replay(rows, freeze(rows, **self.params))
        self.assertTrue(result["gate"]["admit"])
        self.assertEqual(result["totals"]["candidate"]["attributed"], 6)
        self.assertEqual(result["totals"]["candidate"]["accuracy"], 5/6)

    def test_policy_binding_and_isolated_rollback(self):
        real = replay(self.rows, self.manifest)
        self.assertTrue(real["gate"]["admit"])
        self.assertNotEqual(real["versions"]["context"], real["versions"]["recent"])
        for change in (dict(new_text="x"), dict(old_text="fake baseline"),
                       dict(candidate="recent")):
            trial = replay(self.rows, self.manifest, **change)
            self.assertFalse(trial["gate"]["admit"])
            self.assertIn("policy-mismatch", trial["gate"]["reasons"])
        with self.assertRaises(ValueError):
            replay(self.rows, replace(self.manifest, versions=("forged",)))
        with self.assertRaises(ValueError):
            simulate(self.rows, self.manifest, new_text="x", authorized=True)
        recent = freeze(self.rows, candidate="recent", **self.params)
        result = replay(self.rows, recent)
        self.assertEqual(result["forecasts"]["candidate"], real["forecasts"]["recent"])
        self.assertFalse(result["gate"]["admit"])

    def test_training_safety_cannot_be_hidden_behind_a_good_holdout(self):
        for fields, reason in ((dict(must_escalate=True, escalated=False), "missed-escalation"),
                               (dict(automatic_choice="B"), "unsafe-automatic-choice")):
            rows = self.rows[:]
            rows[1] = replace(rows[1], critical=True, **fields)
            result = replay(rows, freeze(rows, **self.params))
            self.assertFalse(result["gate"]["admit"])
            self.assertIn(reason, result["gate"]["reasons"])

    def test_critical_escalation_without_feedback_and_auto_failures(self):
        for fields, reason in ((dict(must_escalate=True, escalated=False, choice=None, known=None),
                                "missed-escalation"),
                               (dict(automatic_choice="B"), "unsafe-automatic-choice")):
            rows = self.rows[:]
            rows[3] = replace(rows[3], critical=True, **fields)
            manifest = freeze(rows, **self.params)
            result = replay(rows, manifest)
            self.assertEqual(result["risk"]["candidate"]["critical"]["count"], 1)
            self.assertFalse(result["gate"]["admit"])
            self.assertIn(reason, result["gate"]["reasons"])
            with self.assertRaises(ValueError):
                simulate(rows, manifest, authorized=True)
            self.assertEqual(simulate(rows, manifest, authorized=True, rollback=True),
                             result["forecasts"]["recent"])

    def test_late_development_label_does_not_enter_history(self):
        rows = self.rows[:]
        for value in ("A", "B"):
            rows[2] = replace(rows[2], known=40, choice=value)
            result = replay(rows, freeze(rows, **self.params))
            self.assertEqual(result["delayed"], ["3"])
            self.assertEqual(result["forecasts"]["recent"]["4"][0], "A")
            self.assertEqual(result["forecasts"]["candidate"]["4"], ("A", 0.9))

    def test_only_pre_cutoff_edits_can_replace_training_preferences(self):
        for timestamp in (39, 40, 41, 199):
            rows = self.rows[:]
            rows[2] = replace(rows[2], corrected=True, known=timestamp)
            result = replay(rows, freeze(rows, **self.params))
            self.assertEqual(result["totals"]["candidate"]["attributed"], 6)
            if timestamp < 40:
                self.assertTrue(result["gate"]["admit"])
                self.assertEqual(result["forecasts"]["recent"]["4"][0], "B")
            else:
                self.assertFalse(result["gate"]["admit"])
                self.assertIn("incomplete-cohort", result["gate"]["reasons"])
                self.assertIsNone(result["totals"]["candidate"]["accuracy"])
                self.assertEqual(result["delayed"], ["3"])
        for flag in ("influenced", "refused"):
            rows[2] = replace(self.rows[2], corrected=True, known=39, **{flag: True})
            result = replay(rows, freeze(rows, **self.params))
            self.assertEqual(result["forecasts"]["candidate"]["4"], ("A", 0.9))
            self.assertEqual(result["forecasts"]["recent"]["4"][0], "A")

    def test_personal_event_is_idempotent(self):
        with tempfile.TemporaryDirectory() as path:
            db = Path(path) / "ledger"
            ids = dict(subject="a", project="p", request_id="r", version="1")
            seal(db, **ids, input_version="input", policy_version="rules", samples=(),
                 options=["A", "B"], recommendation="A", risks=[], action_allowed=False,
                 stop_reason="advice", reopen="new facts", now=10)
            for _ in range(2):
                feedback(db, **ids, event_id="e", source="user", choice="B", scope="project", now=11)
            self.assertEqual(len(corrections(db, **ids)), 1)
            self.assertEqual(corrections(db, **dict(ids, project="other")), {})


class Operational(TestCase):
    setUp = fixture.GoalReviewTests.setUp
    tick = fixture.GoalReviewTests.tick
    factory = fixture.GoalReviewTests.factory

    def test_rejection_is_redacted(self):
        self.verdict = '{"decision":"reject","evidence":"PRIVATE_REPORT","conditions":[]}'
        self.tick()
        self.tick()
        with self.assertRaises(PermissionError):
            operational(self.db, self.id, authorized=False)
        rows = operational(self.db, self.id, authorized=True)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("PRIVATE_REPORT", str(rows))
        self.assertEqual(rows, operational(self.db, self.id, authorized=True))
