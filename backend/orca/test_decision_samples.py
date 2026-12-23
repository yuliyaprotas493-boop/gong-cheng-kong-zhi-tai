"""Check the live private projection against corrections, withdrawals and retries."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import owner_memory as notes
from decision_learning import freeze, replay
from decision_observer import observe, import_choice
from decision_record import outcomes
from decision_samples import cases, history, record
from decision_tradeoff import Candidate, CallBudget, Inquiry
from scoped_memory import Scope


class Samples(TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.db = Path(home.name) / "ledger"
        self.scope = Scope("owner", "p", "zhongshu.1", "choice-history", 1, "personal")
        self.args = dict(subject="owner", project="p", version="1")

    def observe(self, number, now):
        memory, refs = history(self.db, self.scope, now)
        return observe(self.db, **self.args, request_id=str(number), input_version="r1",
                       policy_version="v1", now=now, memory=memory, scope=self.scope, refs=refs,
                       domain="engineering", context="mobile", weights=(3000, 8000),
                       candidates=[Candidate(k, 3, 2, True, ("source",), "risk", "reason")
                                   for k in ("A", "B")],
                       inquiry=Inquiry("maintenance", "e1", "engineering"),
                       budget=CallBudget(5, 1, 1, 0, 1, 2, 1))

    def save(self, decision, answer, now, **changes):
        return record(self.db, "goal", self.scope, decision, answer, now,
                      document="d"+decision["request_id"], family="f"+decision["request_id"],
                      **changes)

    def test_predict_before_feedback_and_distinct_scope(self):
        d = self.observe(1, 10)
        for decision, at in ((d, 10), (dict(d, recommendation="B"), 11)):
            with self.assertRaises(ValueError):
                self.save(decision, "A", at)
        self.assertTrue(self.save(d, "A", 11))
        self.assertFalse(self.save(d, "A", 12))
        with self.assertRaises(ValueError):
            self.save(d, "B", 12)
        self.assertEqual(cases(self.db, self.scope, 10), [])
        for field in (dict(project="other"), dict(owner="other"), dict(generation=2)):
            scope = replace(self.scope, **field)
            self.assertEqual(cases(self.db, scope, 20), [])
            self.assertEqual(history(self.db, scope, 20)[1], ())
            with self.assertRaises((PermissionError, ValueError)):
                record(self.db, "goal", scope, d, "B", 21, document="d", family="f")
        for field in (dict(purpose="wrong"), dict(visibility="project"), dict(seat="planner")):
            with self.assertRaises(PermissionError):
                history(self.db, replace(self.scope, **field), 12)
        self.assertEqual(self.observe(2, 11)["prediction"]["personal"]["examples"], 0)
        self.save(self.observe(3, 13), "A", 14, once=True)
        self.save(self.observe(4, 15), "A", 16, shown=["B"])
        self.assertEqual(len(cases(self.db, self.scope, 17)), 2)
        self.assertEqual(len(history(self.db, self.scope, 17)[1]), 1)
        self.assertTrue(cases(self.db, self.scope, 17)[1].influenced)
        self.assertEqual(len(notes.list_items(self.db, "goal")), 2)

    def test_only_latest_valid_answer_and_no_audit_reimport(self):
        d = self.observe(1, 10)
        self.save(d, "A", 11)
        item, = notes.list_items(self.db, "goal")
        self.assertEqual(item["options"], ["A", "B"])
        self.save(self.observe(2, 12), "A", 13)
        self.assertEqual(self.observe(3, 14)["prediction"]["personal"]["choice"], "A")
        with self.assertRaises(ValueError):
            notes.change(self.db, "goal", item["id"], 1, "C")
        with patch("owner_memory.time.time", return_value=15):
            notes.change(self.db, "goal", item["id"], 1, "B")
        self.assertEqual(len(cases(self.db, self.scope, 14)), 1)
        self.assertIsNone(self.observe(4, 16)["prediction"]["personal"]["choice"])
        self.assertFalse(self.save(d, "A", 17))
        memory, refs = history(self.db, self.scope, 18)
        notes.change(self.db, "goal", item["id"], 2)
        with self.assertRaises(PermissionError):
            memory.compile(self.scope, required=refs, now=18)
        self.assertFalse(self.save(d, "A", 19))
        ids = self.args | dict(request_id="1")
        event, = outcomes(self.db, **ids)
        self.assertEqual(outcomes(self.db, **ids, learnable=True), [])
        memory, refs = history(self.db, self.scope, 20)
        self.assertIsNone(import_choice(self.db, **ids, memory=memory, scope=self.scope,
                                        now=20, event_id=event["event_id"]))
        self.assertEqual(len(refs), 1)
        self.assertEqual(self.observe(5, 21)["prediction"]["personal"]["examples"], 1)

    def test_frozen_trial_expires_on_withdrawal(self):
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i), answer, 10*i+1)
        cohort = cases(self.db, self.scope, 100)
        frozen = freeze(cohort, project="p", cutoff=40, end=100)
        self.assertTrue(replay(cohort, frozen)["gate"]["admit"])
        item = notes.list_items(self.db, "goal")[0]
        notes.change(self.db, "goal", item["id"], item["version"])
        with self.assertRaises(PermissionError):
            replay(cohort, frozen)
        with self.assertRaises(ValueError):
            replay(cases(self.db, self.scope, 100), frozen)

    def test_ordinary_notes_are_not_choices(self):
        notes.import_item(self.db, "goal", "ordinary", authorized=True,
                          source="本人明确选择", scope="当前项目", text="A", audience=self.scope)
        self.assertEqual(history(self.db, self.scope, 100)[1], ())
        self.assertEqual(cases(self.db, self.scope, 100), [])
