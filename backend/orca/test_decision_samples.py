"""Check the live private projection against corrections, withdrawals and retries."""
from copy import copy, deepcopy
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import owner_memory as notes
import decision_learning as learning
import decision_record as ledger
import decision_samples as samples
from decision_learning import freeze, replay, simulate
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

    def observe(self, number, now, **changes):
        memory, refs = history(self.db, self.scope, now)
        return observe(self.db, **self.args, request_id=str(number), input_version="r1",
                       policy_version="v1", now=now, memory=memory, scope=self.scope, refs=refs,
                       domain="engineering", context="mobile", weights=(3000, 8000),
                       candidates=[Candidate(k, 3, 2, True, ("source",), "risk", "reason")
                                   for k in ("A", "B")],
                       inquiry=Inquiry("maintenance", "e1", "engineering"),
                       budget=CallBudget(5, 1, 1, 0, 1, 2, 1), **changes)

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
        cached = copy(memory)
        memory.compile(self.scope, required=refs, now=18)
        notes.change(self.db, "goal", item["id"], 2)
        for old in (memory, cached):
            with self.assertRaises(PermissionError):
                old.compile(self.scope, required=refs, now=18)
        self.assertFalse(self.save(d, "A", 19))
        ids = self.args | dict(request_id="1")
        event, = outcomes(self.db, **ids)
        self.assertEqual(outcomes(self.db, **ids, learnable=True), [])
        memory, refs = history(self.db, self.scope, 20)
        self.assertIsNone(import_choice(self.db, **ids, memory=memory, scope=self.scope,
                                        now=20, event_id=event["event_id"]))
        self.assertEqual(len(refs), 1)
        self.assertEqual(self.observe(5, 21)["prediction"]["personal"]["examples"], 1)

    def test_no_risk_source_cannot_pass(self):
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i), answer, 10*i+1)
        cohort = cases(self.db, self.scope, 100)
        frozen = freeze(cohort, project="p", cutoff=40, end=100)
        result = replay(cohort, frozen)
        self.assertFalse(result["gate"]["admit"])
        self.assertIn("unknown-safety", result["gate"]["reasons"])
        self.assertEqual(result["risk"]["candidate"]["unknown"]["count"], 6)
        self.assertIsNone(result["metrics"]["candidate"]["engineering"]["missed_escalation"])
        with self.assertRaises(ValueError):
            simulate(cohort, frozen, authorized=True)

    def test_detached_replay_cannot_restore_withdrawn_choices(self):
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i), answer, 10*i+1)
        cohort = cases(self.db, self.scope, 100)
        frozen = freeze(cohort, project="p", cutoff=40, end=100)
        item = notes.list_items(self.db, "goal")[0]
        notes.change(self.db, "goal", item["id"], item["version"])
        class FakeBatch(list):
            def assert_current(self):
                pass

        restored = [learning.Case(**asdict(c)) for c in cohort]
        for detached in [list(cohort), tuple(cohort), cohort[:], copy(cohort), deepcopy(cohort),
                         FakeBatch(cohort), restored, [replace(c, owner_ref=None) for c in cohort],
                         [replace(c, owner_ref=None, event=c.event.removeprefix("owner:")) for c in cohort]]:
            with self.assertRaises(PermissionError):
                replay(detached, frozen)
            with self.assertRaises(PermissionError):
                simulate(detached, frozen, authorized=True, rollback=True)
            with self.assertRaises(PermissionError):
                freeze(detached, project="p", cutoff=40, end=100)

    def test_original_feedback_repairs_only_its_pending_project_choice(self):
        d = self.observe(1, 10)
        args = self.db, "goal", self.scope, d
        keys = dict(document="d1", family="f1")
        with notes._store(self.db, "goal", write=True, create=True):
            pass
        feedback = ledger.feedback

        def interrupted(*args, **kwargs):
            feedback(*args, **kwargs)
            raise OSError("interrupted")

        with patch.object(ledger, "feedback", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.save(d, "A", 11, shown=["B"])
        self.assertEqual(len(outcomes(self.db, **self.args, request_id="1")), 1)
        self.assertEqual(notes.list_items(self.db, "goal"), [])
        self.assertEqual(samples.response_state(*args, **keys), "pending")
        with self.assertRaises(ValueError):
            samples.recover(*args, 12, document="other", family="f1")
        with self.assertRaises(ValueError):
            self.save(d, "B", 12)
        self.assertTrue(samples.recover(*args, 12, **keys))
        self.assertEqual(samples.response_state(*args, **keys), "project")
        case, = cases(self.db, self.scope, 13)
        self.assertEqual((case.choice, case.original_at, case.known, case.influenced), ("A", 11, 12, True))
        self.assertEqual(cases(self.db, self.scope, 11), [])
        item, = notes.list_items(self.db, "goal")
        notes.change(self.db, "goal", item["id"], 1)
        self.assertFalse(samples.recover(*args, 14, **keys))
        self.assertEqual(cases(self.db, self.scope, 14), [])
        once = self.observe(2, 15)
        self.save(once, "A", 16, once=True)
        args = self.db, "goal", self.scope, once
        keys = dict(document="d2", family="f2")
        self.assertEqual(samples.response_state(*args, **keys), "once")
        with self.assertRaises(ValueError):
            samples.recover(*args, 17, **keys)

    def test_frozen_trial_expires_on_withdrawal(self):
        safety = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i, safety=safety), answer, 10*i+1)
        cohort = cases(self.db, self.scope, 100)
        frozen = freeze(cohort, project="p", cutoff=40, end=100)
        self.assertTrue(replay(cohort, frozen)["gate"]["admit"])
        item = notes.list_items(self.db, "goal")[0]
        notes.change(self.db, "goal", item["id"], item["version"])
        with self.assertRaises(PermissionError):
            replay(cohort, frozen)
        with self.assertRaises(ValueError):
            replay(cases(self.db, self.scope, 100), frozen)

    def test_project_escalation_is_provenanced_and_immutable(self):
        safety = dict(source="private", version=1, critical=True, mustEscalate=True, escalated=False)
        for bad in (dict(version=True), dict(source=""), dict(critical=1), dict(untrusted="ignored")):
            with self.assertRaises(ValueError):
                self.observe(1, 10, safety=safety | bad)
        for i, answer in enumerate("AABAAA", 1):
            d = self.observe(i, 10*i, safety=safety)
            self.save(d, answer, 10*i+1)
        cohort = cases(self.db, self.scope, 100)
        result = replay(cohort, freeze(cohort, project="p", cutoff=40, end=100))
        self.assertIn("missed-escalation", result["gate"]["reasons"])
        self.assertEqual(result["risk"]["candidate"]["critical"]["missed_escalation"], 1)
        self.assertNotIn("private", str(result))
        cohort[-1] = replace(cohort[-1], escalated=True)
        with self.assertRaises(PermissionError):
            freeze(cohort, project="p", cutoff=40, end=100)

    def test_window_excludes_later_feedback_and_rechecks_during_replay(self):
        safety = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i, safety=safety), answer, 10*i+1)
        cohort = cases(self.db, self.scope, 99)
        frozen = freeze(cohort, project="p", cutoff=40, end=100)
        self.save(self.observe(10, 100, safety=safety), "B", 101)
        self.assertTrue(replay(cohort, frozen)["gate"]["admit"])
        self.assertEqual(len(cases(self.db, self.scope, 102)), 10)
        original = learning._interval
        item = next(n for n in notes.list_items(self.db, "goal") if n["id"] == cohort[-1].owner_ref)

        def concurrent_correction(*args, **kwargs):
            if not item.get("changed"):
                with patch("owner_memory.time.time", return_value=103):
                    notes.change(self.db, "goal", item["id"], 1, "A")
                item["changed"] = True
            return original(*args, **kwargs)

        with patch.object(learning, "_interval", side_effect=concurrent_correction):
            with self.assertRaises(PermissionError):
                simulate(cohort, frozen, authorized=True)
        self.assertEqual(len(cases(self.db, self.scope, 99)), 8)
        with self.assertRaises(PermissionError):
            replay(cohort, frozen)
        latest = cases(self.db, self.scope, 104)
        self.assertEqual((len(latest), latest[-1].choice, latest[-1].known), (10, "A", 103))
        self.assertNotEqual(latest[-1].event, cohort[-1].event)

    def test_unlabelled_risk_bound_to_scope_window_and_copies(self):
        safe = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        missed = dict(safe, critical=True, mustEscalate=True)
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i, safety=safe), answer, 10*i+1)
        params = dict(project="p", cutoff=40, end=100)
        original = cases(self.db, self.scope, 99)
        frozen = freeze(original, **params)
        self.assertTrue(replay(original, frozen)["gate"]["admit"])
        self.observe(11, 92, safety=missed)
        self.save(self.observe(12, 93, safety=missed), "B", 94, once=True)
        self.save(self.observe(13, 95, safety=missed), "B", 96, shown=["A"])
        self.observe(14, 97)
        self.observe(15, 100, safety=missed)
        for stale in (original, copy(original), deepcopy(original)):
            with self.assertRaises(PermissionError):
                replay(stale, frozen)
            with self.assertRaises(PermissionError):
                simulate(stale, frozen, authorized=True, rollback=True)
        self.assertEqual(len(history(self.db, self.scope, 99)[1]), 9)
        cohort = cases(self.db, self.scope, 99)
        self.assertEqual(len(cohort), 10)
        with self.assertRaises(ValueError):
            replay(cohort, frozen)
        with self.assertRaises(ValueError):
            freeze(cases(self.db, self.scope, 91), **params)
        frozen = freeze(cohort, **params)
        trial = replay(cohort, frozen)
        self.assertFalse(trial["gate"]["admit"])
        for reason in ("unknown-safety", "missed-escalation"):
            self.assertIn(reason, trial["gate"]["reasons"])
        totals = trial["totals"]["candidate"]
        self.assertEqual((totals["count"], totals["attributed"], totals["covered"]), (10, 6, 6))
        self.assertEqual((totals["once"], totals["unanswered"], totals["influenced"]), (1, 2, 1))
        self.assertEqual(totals["safety_unknown"], 1)
        risk = trial["risk"]["candidate"]["critical"]
        self.assertEqual((risk["count"], risk["attributed"], risk["missed_escalation"]), (3, 0, 1))
        self.assertEqual(len(trial["forecasts"]["candidate"]), 7)
        other = cases(self.db, replace(self.scope, generation=2), 99)
        self.assertEqual(other.assert_current(), ())
        cohort._missing = ()
        with self.assertRaises(PermissionError):
            freeze(cohort, **params)

    def test_removing_the_only_error_cannot_promote_a_candidate(self):
        safe = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i, safety=safe | dict(critical=i == 9)), answer, 10*i+1)
        params = dict(project="p", cutoff=40, end=100)
        original = cases(self.db, self.scope, 99)
        result = replay(original, freeze(original, **params))
        self.assertIn("safety-regression", result["gate"]["reasons"])
        notes.change(self.db, "goal", original[-1].owner_ref, 1)
        current = cases(self.db, self.scope, 99)
        manifest = freeze(current, **params)
        result = replay(current, manifest)
        self.assertEqual(result["totals"]["candidate"]["attributed"], 5)
        self.assertEqual(result["risk"]["candidate"]["critical"]["unavailable"], 1)
        self.assertIsNone(result["gate"]["new_rate"])
        self.assertIsNone(result["metrics"]["candidate"]["engineering"]["accuracy"])
        self.assertIn("incomplete-cohort", result["gate"]["reasons"])
        self.assertFalse(result["gate"]["admit"])
        with self.assertRaises(ValueError):
            simulate(current, manifest, authorized=True)

    def test_current_correction_is_personal_but_not_independent_evidence(self):
        safe = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i, safety=safe), answer, 10*i+1)
        prior = cases(self.db, self.scope, 99)
        with patch("owner_memory.time.time", return_value=102):
            for old in (prior[2], prior[-1]):
                notes.change(self.db, "goal", old.owner_ref, 1, "A")
        current = cases(self.db, self.scope, 103)
        corrected = [c for c in current if c.corrected]
        self.assertEqual([c.choice for c in corrected], ["A", "A"])
        self.assertFalse(any(c.attributed for c in corrected))
        self.assertEqual(len(history(self.db, self.scope, 103)[1]), 9)
        result = replay(current, freeze(current, project="p", cutoff=40, end=104))
        totals = result["totals"]["candidate"]
        self.assertEqual((totals["attributed"], totals["corrected"], totals["count"]), (5, 1, 6))
        self.assertIn("incomplete-cohort", result["gate"]["reasons"])
        self.assertIsNone(totals["accuracy"])
        self.assertFalse(result["gate"]["admit"])
        # A withdrawn development answer invalidates an old window. A fresh
        # comparison still runs on independent labels without recalling it.
        self.save(self.observe(10, 103, safety=safe), "A", 104)
        with patch("owner_memory.time.time", return_value=105):
            notes.change(self.db, "goal", prior[2].owner_ref, 2)
        self.save(self.observe(11, 106, safety=safe), "A", 107)
        for cutoff, end, stale in ((103, 105, True), (103, 106, True),
                                   (105, 108, True), (106, 108, False)):
            window = cases(self.db, self.scope, end-1)
            result = replay(window, freeze(window, project="p", cutoff=cutoff, end=end))
            self.assertEqual("incomplete-cohort" in result["gate"]["reasons"], stale)
            self.assertNotIn(prior[2].owner_ref, [c.owner_ref for c in window])

    def test_new_holdout_after_revisions_can_still_pass(self):
        safe = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        for i, answer in enumerate("AAB", 1):
            self.save(self.observe(i, 10*i, safety=safe), answer, 10*i+1)
        self.save(self.observe(4, 40, safety=safe), "B", 41)
        old = cases(self.db, self.scope, 42)[-1]
        with patch("owner_memory.time.time", return_value=43):
            notes.change(self.db, "goal", old.owner_ref, 1, "A")
        original = cases(self.db, self.scope, 44)
        result = replay(original, freeze(original, project="p", cutoff=40, end=45))
        self.assertIn("incomplete-cohort", result["gate"]["reasons"])
        self.assertFalse(result["gate"]["admit"])
        self.assertEqual(result["totals"]["candidate"]["attributed"], 0)
        for i, answer in enumerate("AAAAAB", 5):
            self.save(self.observe(i, 10*i, safety=safe), answer, 10*i+1)
        fresh = cases(self.db, self.scope, 109)
        result = replay(fresh, freeze(fresh, project="p", cutoff=50, end=110))
        # The last corrected preference is also the recent baseline.
        self.assertIn("no-improvement", result["gate"]["reasons"])
        self.assertEqual(result["totals"]["recent"]["accuracy"], 5/6)
        self.assertEqual(result["totals"]["candidate"]["accuracy"], 5/6)
        for i, answer in enumerate("AAAAAB", 11):
            self.save(self.observe(i, 10*i, safety=safe), answer, 10*i+1)
        fresh = cases(self.db, self.scope, 169)
        result = replay(fresh, freeze(fresh, project="p", cutoff=110, end=170))
        self.assertTrue(result["gate"]["admit"])
        self.assertEqual(result["totals"]["candidate"]["accuracy"], 5/6)

    def test_frozen_preferences_share_the_observer_history_budget(self):
        safe = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        for i, answer in enumerate("AAB", 1):
            self.save(self.observe(i, 10*i, safety=safe), answer, 10*i+1)
        memory, refs = history(self.db, self.scope, 40)
        budget = memory.compile(self.scope, required=refs[:2], now=40).used_bytes
        with patch("decision_observer.HISTORY_BYTES", budget):
            d = self.observe(4, 40, safety=safe)
            personal = d["prediction"]["personal"]
            self.assertEqual((personal["examples"], personal["choice"]), (2, None))
            self.save(d, "A", 41)
            cohort = cases(self.db, self.scope, 49)
            frozen = freeze(cohort, project="p", cutoff=40, end=50)
            result = replay(cohort, frozen)
            forecast = result["forecasts"]["candidate"][cohort[-1].event]
            self.assertEqual(forecast, (personal["choice"], personal["probability"]))
        with self.assertRaises(ValueError):
            replay(cohort, frozen)

    def test_ordinary_notes_are_not_choices(self):
        notes.import_item(self.db, "goal", "ordinary", authorized=True,
                          source="本人明确选择", scope="当前项目", text="A", audience=self.scope)
        self.assertEqual(history(self.db, self.scope, 100)[1], ())
        self.assertEqual(cases(self.db, self.scope, 100), [])
