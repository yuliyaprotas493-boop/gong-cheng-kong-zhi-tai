"""Private projection chronology, with real temporary ledgers."""
from unittest import TestCase
from unittest.mock import patch

import decision_record as ledger
import decision_samples as samples
import owner_memory as notes
import test_decision_samples as fixture
from decision_learning import freeze, replay

SAFE = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)


class Projection(TestCase):
    setUp = fixture.Samples.setUp
    observe = fixture.Samples.observe
    save = fixture.Samples.save

    def pending(self, i):
        original = ledger.feedback

        def fail(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError("interrupted")

        d = self.observe(i, 10*i, safety=SAFE)
        with patch.object(ledger, "feedback", side_effect=fail), self.assertRaises(OSError):
            self.save(d, "A", 10*i+1)
        return d

    def trial(self, cutoff, end):
        batch = samples.cases(self.db, self.scope, end-1)
        return replay(batch, freeze(batch, project="p", cutoff=cutoff, end=end))

    def test_late_repair_and_legacy_backdating_do_not_rewrite_frozen_training(self):
        first, second = self.pending(1), self.pending(2)
        for i, answer in enumerate("ABBAAAAAB", 3):
            d = self.observe(i, i*10, safety=dict(SAFE, critical=i == 6))
            if i == 6:
                self.assertEqual(d["prediction"]["personal"]["choice"], "B")
            self.save(d, answer, i*10+1)
        before = self.trial(60, 115)
        self.assertIn("safety-regression", before["gate"]["reasons"])
        self.assertTrue(samples.recover(self.db, "goal", self.scope, first, 115, document="d1", family="f1"))
        self.assertTrue(self.save(second, "A", 115))
        self.assertEqual(self.trial(60, 115), before)
        for cutoff in (60, 61):
            report = self.trial(cutoff, 116)
            self.assertIn("incomplete-cohort", report["gate"]["reasons"])
            self.assertIsNone(report["totals"]["candidate"]["accuracy"])
            self.assertEqual(len(report["delayed"]), 2 if cutoff == 60 else 3)
        # Simulate an old database where version one stored the event time.
        with notes._store(self.db, "goal", write=True) as conn:
            for d in (first, second):
                conn.execute("UPDATE notes SET known=? WHERE id=?",
                             (d["sealed_at"] + 1, ledger._digest("choice", d["key"])))
        report = self.trial(60, 115)
        self.assertFalse(report["gate"]["admit"])
        self.assertIn("incomplete-cohort", report["gate"]["reasons"])

    def test_recovery_keeps_age_and_versions_have_distinct_visibility(self):
        old = self.pending(1)
        t = 31*86400
        self.save(self.observe(2, t-3, safety=SAFE), "B", t-2)
        self.assertTrue(self.save(old, "A", t))
        self.assertFalse(self.save(old, "A", t+1))
        self.assertEqual(len(samples.history(self.db, self.scope, t)[1]), 1)
        d = self.observe(3, t+1, safety=SAFE)
        self.assertEqual(d["prediction"]["personal"]["choice"], "B")
        self.save(d, "B", t+2)
        report = self.trial(t+1, t+3)
        self.assertNotIn("incomplete-cohort", report["gate"]["reasons"])
        self.assertEqual(report["totals"]["candidate"]["accuracy"], 1)
        item = next(c for c in samples.cases(self.db, self.scope, t+2) if c.request == "1")
        self.assertEqual((item.original_at, item.projected_at, item.known), (11, t, t))
        with patch("owner_memory.time.time", return_value=t+3):
            notes.change(self.db, "goal", item.owner_ref, 1, "B")
        edited = samples.cases(self.db, self.scope, t+3)[-1]
        self.assertEqual((edited.original_at, edited.projected_at, edited.effective_at), (11, t, t+3))
        self.assertIn("incomplete-cohort", self.trial(t+1, t+4)["gate"]["reasons"])
        with patch("owner_memory.time.time", return_value=t+4):
            notes.change(self.db, "goal", item.owner_ref, 2)
        self.assertIn("incomplete-cohort", self.trial(t+1, t+5)["gate"]["reasons"])
        self.assertNotIn(item.owner_ref, samples.history(self.db, self.scope, t+5)[1])

    def test_same_second_answers_cannot_displace_prior_history(self):
        for i, answer in enumerate("AAB", 1):
            self.save(self.observe(i, 10*i, safety=SAFE), answer, 10*i+1)
        memory, refs = samples.history(self.db, self.scope, 40)
        size = memory.compile(self.scope, required=refs, now=40).used_bytes
        self.save(self.observe(4, 40, safety=SAFE), "B", 50)
        with patch("decision_observer.HISTORY_BYTES", size):
            d = self.observe(5, 50, safety=dict(SAFE, critical=True))
            self.assertEqual(len(d["samples"]), 3)
            self.assertEqual(d["prediction"]["personal"]["choice"], "A")
            self.assertEqual(self.observe(5, 51, safety=dict(SAFE, critical=True)), d)
            self.save(d, "A", 51)
            result = self.trial(50, 52)
            self.assertEqual(len(result["delayed"]), 1)
            self.assertEqual(result["risk"]["candidate"]["critical"]["accuracy"], 1)
