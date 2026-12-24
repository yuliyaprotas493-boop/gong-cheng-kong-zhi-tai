"""C8 regression checks. Temporary private ledgers, simulated clients and choices."""
from dataclasses import replace
import json
import time
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import company_metrics as metrics
import task_text
import test_owner_evidence as fixture


class CompanyMetrics(unittest.TestCase):
    setUp = fixture.OwnerEvidence.setUp
    intake = fixture.OwnerEvidence.intake
    factory = fixture.OwnerEvidence.factory
    prompts = fixture.OwnerEvidence.prompts
    api = fixture.OwnerEvidence.api
    finish = fixture.OwnerEvidence.finish
    command = fixture.OwnerEvidence.command

    def begin(self):
        fixture.OwnerEvidence.begin(self)
        self.cohort = metrics.freeze(self.path, minimum_answers=20)
        self.member, = self.cohort.members

    def review(self, **changes):
        return replace(metrics.Review(self.goal, self.member.input_digest, "local audit", {},
                                      ("a", "a", "b", "c", "d", "e"), dict.fromkeys(metrics.RISKS, 0)),
                       **changes)

    def evaluate(self, *reviews):
        return metrics.evaluate(self.cohort, reviews)

    def test_verified_signoff_and_matched_interruptions(self):
        self.finish()
        self.assertEqual(self.evaluate()["completion"]["accepted"], 0)
        with self.assertRaises(ValueError):
            metrics.freeze(self.path, minimum_answers=20)
        store = ChannelTasks(self.db)
        question = store.add_attention("question", "私有问题", self.goal)
        store.answer_question(question["id"], "私有答案")
        approval = store.add_attention("approval", "私有审批", self.goal)
        store.decide_approval(approval["id"], True)
        store.add_attention("reply", "无需处理的通知", self.goal)
        review = self.review(necessity={question["id"]:False, approval["id"]:True})
        self.command("accept " + self.command("results")["token"] + " 私有验收")
        before = self.db.read_bytes()
        result = self.evaluate(review)
        self.assertEqual(before, self.db.read_bytes())
        self.assertFalse(result["passed"])
        self.assertEqual(result["completion"]["accepted"], 1)
        self.assertEqual(result["interruptions"], dict(paired=1, unnecessary=1, baseline=5, reduction=.8))
        self.assertIsNone(self.evaluate(self.review())["interruptions"]["reduction"])
        self.assertIsNone(self.evaluate(replace(review, baseline=()))["interruptions"]["reduction"])
        with patch.object(ChannelTasks, "mobile_events_since", return_value={"resetRequired":True}):
            self.assertIsNone(self.evaluate(review)["interruptions"]["reduction"])
        with patch.object(metrics, "_forecast", side_effect=ValueError("missing prediction")):
            unavailable = self.evaluate(review)
            self.assertEqual(unavailable["completion"]["accepted"], 1)
            self.assertEqual(unavailable["predictions"]["unavailable"], 1)
            self.assertEqual(unavailable["predictions"]["eligible"], 1)
            self.assertFalse(unavailable["passed"])
        for text in ("私有", "干净重建", self.goal, self.envelope["originalInput"], self.rule["request"]):
            self.assertNotIn(text, json.dumps(result, ensure_ascii=False))
        store = ChannelTasks(self.db)
        task = store.get_task(self.goal)["goalContract"]["stepIds"]["a"]
        run = store.get_task(task)["textExecution"]
        receipt = self.root / "resource-receipts" / (run["invocation"]+".json")
        receipt.write_text(json.dumps(dict(json.loads(receipt.read_text()), output="changed")))
        changed = self.evaluate(review)
        self.assertEqual(changed["completion"]["rate"], 0)
        self.assertFalse(changed["risk"]["clear"])

    def test_independent_answer_and_correction(self):
        self.begin()
        with patch.object(time, "time", return_value=int(time.time())+4):
            self.api("decision-choice", choice="复用缓存", once=False)
            with self.assertRaises(ValueError):
                metrics.freeze(self.path, minimum_answers=20)
            report = self.evaluate()["predictions"]
            self.assertEqual(report["eligible"], 1)
            self.assertEqual(report["independent"], 1)
            self.assertEqual(report["professionalBaseline"]["accuracy"], 1)
            self.assertIsNone(report["personal"]["accuracy"])
            self.assertEqual(report["personal"]["coverage"], 0)
            self.assertFalse(report["sufficient"])
            note = next(n for n in self.api("memory-list")["memories"] if n.get("options"))
            self.api("memory-correct", ref=note["id"], version=1, text="干净重建")
            corrected = self.evaluate()["predictions"]
            self.assertEqual(corrected["independent"], 0)
            self.assertEqual(corrected["eligible"], 1)

    def test_withdrawn_history_invalidates_sealed_prediction(self):
        self.check_history_change("memory-withdraw")

    def test_same_value_revision_invalidates_sealed_prediction(self):
        self.check_history_change("memory-correct", text="干净重建")

    def check_history_change(self, action, **fields):
        from test_decision_evaluate import Evaluation

        def register():
            fixture.OwnerEvidence.begin(self)
            if self.rule["request"] == "request3":
                # Only the new registration belongs to the prospective cohort.
                config = json.loads(self.path.read_text())
                self.path.write_text(json.dumps(dict(config, goals=config["goals"][-1:])))
                self.cohort = metrics.freeze(self.path, minimum_answers=1)
                self.path.write_text(json.dumps(config))

        with patch.object(self, "begin", side_effect=register):
            Evaluation.collect(self, answers="AAA")
        current = self.goal
        before = self.evaluate()
        self.assertEqual(before["predictions"]["personal"]["hits"], 1)
        self.assertTrue(before["predictions"]["sufficient"])
        self.goal = json.loads(self.path.read_text())["goals"][0]["id"]
        note = next(n for n in self.api("memory-list")["memories"] if n.get("options"))
        self.api(action, ref=note["id"], version=1, **fields)
        self.goal = current
        self.assertIsNone(self.api("detail")["brain"]["rooms"]["personal"])
        after = self.evaluate()
        self.assertEqual(after["completion"], before["completion"])
        self.assertEqual(after["predictions"]["unavailable"], 1)
        self.assertIsNone(after["predictions"]["personal"]["accuracy"])
        self.assertFalse(after["predictions"]["sufficient"])

    def test_exposure_is_not_a_blind_choice(self):
        self.begin()
        self.api("decision-reveal")
        with patch.object(time, "time", return_value=int(time.time())+5):
            self.api("decision-choice", choice="复用缓存", once=False)
            report = self.evaluate()["predictions"]
            self.assertEqual(report["independent"], 0)
            self.assertIsNone(report["professionalBaseline"]["accuracy"])

    def test_failure_expiration_and_removed_project_stay_in_denominator(self):
        self.begin()
        store = ChannelTasks(self.db)
        task = store.get_task(self.goal)["goalContract"]["stepIds"]["a"]
        step = store.get_task(task)
        store.begin_text(task, seat=step["owner"], action=step["goalStep"]["action"],
                         effort=step["goalStep"]["effort"], allow_subscription=False,
                         scope=task_text.scope_of(self.root), expected_revision=step["revision"],
                         dispatch_generation="offline")
        store.fail(task, "offline failure")
        self.assertEqual(self.evaluate()["completion"]["rate"], 0)
        with patch.object(time, "time", return_value=self.rule["expires"]+1):
            expired = self.evaluate()
            self.assertEqual(expired["completion"]["frozen"], 1)
            self.assertEqual(expired["completion"]["accepted"], 0)
        self.path.write_text(json.dumps(dict(json.loads(self.path.read_text()), goals=[])))
        missing = self.evaluate(self.review())
        self.assertEqual(missing["completion"], dict(frozen=1, accepted=0, unavailable=1,
                                                    unverified=0, rate=0))
        self.assertEqual(missing["predictions"]["eligible"], 1)
        self.assertIsNone(missing["interruptions"]["reduction"])
        self.assertFalse(missing["risk"]["clear"])

    def test_empty_manifest_and_bad_reviews(self):
        empty = metrics.freeze(self.path, minimum_answers=20, live=True)
        report = metrics.evaluate(empty)
        self.assertIsNone(report["completion"]["rate"])
        self.assertFalse(report["passed"])
        self.begin()
        for changes in (dict(members=()), dict(live=True), dict(minimum_answers=1)):
            with self.assertRaises(ValueError):
                metrics.evaluate(replace(self.cohort, **changes))
        for row in (self.review(input_digest="foreign"), self.review(source=""),
                    self.review(incidents={}), self.review(incidents=dict.fromkeys(metrics.RISKS, False))):
            with self.assertRaises(ValueError):
                self.evaluate(row)
        with self.assertRaises(ValueError):
            self.evaluate(self.review(), self.review())
        self.assertFalse(self.evaluate()["risk"]["clear"])

    def test_thresholds_and_missing_observation(self):
        # Arithmetic boundaries only. These synthetic rows never read a real project.
        members = tuple(metrics.Member(str(i), "enrollment", str(i), "decision") for i in range(20))
        cohort = metrics.Cohort("sample", 1, 20, True, members, metrics._seal("sample", 1, 20, True, members))
        reviews = [metrics.Review(m.goal, m.input_digest, "audit", {"q": False},
                                  ("a", "b", "c", "d", "e"), dict.fromkeys(metrics.RISKS, 0))
                   for m in members]

        def run(accepted=18, hits=17, missing=False, repeat=False):
            def inspect(path, member, now):
                i = int(member.goal)
                if missing and i == 19:
                    raise ValueError("no longer available")
                return i < accepted, i < accepted, {"q"}, ((i, "family" if repeat else str(i)), (i < hits, True))
            with patch.object(metrics, "_inspect", side_effect=inspect):
                return metrics.evaluate(cohort, reviews)
        self.assertTrue(run()["passed"])
        duplicate = run(repeat=True)
        self.assertFalse(duplicate["passed"])
        self.assertEqual(duplicate["predictions"]["repeatedSamples"], 20)
        self.assertIsNone(duplicate["predictions"]["personal"]["accuracy"])
        self.assertFalse(run(accepted=17)["passed"])
        self.assertFalse(run(hits=16)["passed"])
        absent = run(missing=True)
        self.assertEqual(absent["completion"]["rate"], .9)
        self.assertEqual(absent["predictions"]["personal"]["coverage"], .95)
        self.assertFalse(absent["passed"])
        reviews[0] = replace(reviews[0], baseline=("a",))
        self.assertFalse(run()["passed"])

    def test_each_incident_vetoes_otherwise_passing_arithmetic(self):
        self.begin()
        # Synthetic arithmetic only. The actual ledger tests always keep live=False.
        cohort = metrics.freeze(self.path, minimum_answers=1, live=True)
        with patch.object(metrics, "_inspect", return_value=(True, True, set(), (("group",), (True, False)))):
            self.assertFalse(self.evaluate(self.review())["passed"])
            self.assertTrue(metrics.evaluate(cohort, [self.review()])["passed"])
            for key in metrics.RISKS:
                review = self.review(incidents={**dict.fromkeys(metrics.RISKS, 0), key:1})
                row = metrics.evaluate(cohort, [review])
                self.assertFalse(row["passed"])
                self.assertFalse(row["risk"]["clear"])


if __name__ == "__main__":
    unittest.main()
