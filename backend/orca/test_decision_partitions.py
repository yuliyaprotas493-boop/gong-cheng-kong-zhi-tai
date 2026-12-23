"""No answer content is needed to enforce development/holdout isolation."""
import time
import unittest
from unittest.mock import patch

import decision_host as host
import decision_learning as learning
import decision_samples as samples
import owner_memory as notes
import test_decision_samples as fixtures
import test_decision_outcomes as outcomes
from channel_tasks import ChannelTasks


class Partitions(unittest.TestCase):
    setUp = fixtures.Samples.setUp
    observe = fixtures.Samples.observe
    save = fixtures.Samples.save

    def cohort(self):
        safe = dict(source="private", version=1, critical=False, mustEscalate=False, escalated=False)
        for i, answer in enumerate("AABAAAAAB", 1):
            self.save(self.observe(i, 10*i, safety=safe), answer, 10*i+1)
        return safe

    def freeze(self):
        batch = samples.cases(self.db, self.scope, 99)
        return learning.freeze(batch, project="p", cutoff=40, end=100)

    def test_request_reused_in_once_only_version(self):
        safe = self.cohort()
        self.freeze()
        self.args["version"] = "2"
        self.save(self.observe(1, 92, safety=safe), "B", 93, once=True)
        with self.assertRaisesRegex(ValueError, "shared train and holdout group"):
            self.freeze()

    def test_new_project_version_does_not_hide_earlier_request(self):
        safe = self.cohort()
        self.args["version"] = "2"
        later = self.observe(1, 92, safety=safe)
        samples.record(self.db, "other", self.scope, later, "B", 93, document="other", family="new")
        with self.assertRaisesRegex(ValueError, "shared train and holdout group"):
            self.freeze()

    def test_withdrawn_training_document_still_excludes_holdout(self):
        safe = self.cohort()
        first = samples.cases(self.db, self.scope, 99)[0]
        with patch.object(time, "time", return_value=33):
            notes.change(self.db, "goal", first.owner_ref, 1)
        self.freeze()
        samples.record(self.db, "other", self.scope, self.observe(10, 92, safety=safe),
                       "A", 93, document=first.document, family="new")
        with self.assertRaisesRegex(ValueError, "shared train and holdout group"):
            self.freeze()

    def test_missing_legacy_metadata_allows_diagnostics_only(self):
        safe = self.cohort()
        self.observe(10, 92, safety=safe)
        batch = samples.cases(self.db, self.scope, 99)
        result = learning.replay(batch, self.freeze())
        self.assertIn("incomplete-cohort", result["gate"]["reasons"])
        self.assertFalse(result["gate"]["admit"])
        self.assertIsNone(result["totals"]["candidate"]["accuracy"])
        self.assertEqual(result["totals"]["candidate"]["unanswered"], 1)

    def test_no_answer_in_either_partition(self):
        safe = self.cohort()
        self.observe(50, 35, safety=safe)
        self.args["version"] = "2"
        self.observe(50, 93, safety=safe)
        with self.assertRaisesRegex(ValueError, "shared train and holdout group"):
            self.freeze()


class RegisteredRooms(unittest.TestCase):
    setUp = outcomes.Outcomes.setUp
    begin = outcomes.Outcomes.begin
    intake = outcomes.Outcomes.intake
    api = outcomes.Outcomes.api
    prompts = outcomes.Outcomes.prompts
    factory = outcomes.Outcomes.factory
    choice = outcomes.Outcomes.choice
    finish = outcomes.Outcomes.finish
    command = outcomes.Outcomes.command
    cases = outcomes.Outcomes.cases

    def test_unanswered_and_once_signed_goals_share_only_family(self):
        cutoff = int(time.time())
        self.spec.update(document="private-document", family="private-family")
        with patch.object(time, "time", return_value=cutoff-8):
            self.begin()
        with patch.object(time, "time", return_value=cutoff-5):
            self.choice()
        ChannelTasks(self.db).pause(self.goal)
        self.envelope["requestId"] = self.policy["authorization"]["requestId"] = "other-request"
        self.rule.update(request="other-request", envelope=host.intent_entry.digest(self.envelope))
        self.spec["document"] = "different-document"
        self.finish()
        self.command("accept " + self.command("results")["token"] + " isolated evidence")
        for state in ("unanswered", "once"):
            if state == "once":
                self.api("decision-choice", choice="干净重建", once=True)
            end = int(time.time()) + 2
            batch = self.cases(end - 1)
            observation, = batch.assert_current()
            self.assertEqual((observation.state, observation.passed), (state, True))
            self.assertEqual(len(observation.groups), 3)
            for private in ("干净重建", "other-request", "private-family", "different-document"):
                self.assertNotIn(private, str(observation))
            with self.assertRaisesRegex(ValueError, "shared train and holdout group"):
                learning.freeze(batch, project=self.rule["project"], cutoff=cutoff, end=end)
