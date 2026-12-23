"""Real isolated owner, review, attention and signature paths with fake clients."""
from datetime import datetime, timezone
import json
import time
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import decision_host as host
import decision_evaluate as cli
import decision_samples as samples
import decision_learning as learning
import decision_record as ledger
import test_owner_evidence as fixture
import test_goal_repair as repair
import decision_outcomes


class Outcomes(unittest.TestCase):
    setUp = fixture.OwnerEvidence.setUp
    begin = fixture.OwnerEvidence.begin
    intake = fixture.OwnerEvidence.intake
    api = fixture.OwnerEvidence.api
    prompts = fixture.OwnerEvidence.prompts
    factory = fixture.OwnerEvidence.factory
    finish = fixture.OwnerEvidence.finish
    command = fixture.OwnerEvidence.command

    def cases(self, now):
        return samples.cases(self.db, host._scope(self.rule), now)

    def choice(self):
        self.api("decision-choice", choice="干净重建", once=False)
        return next(n["id"] for n in self.api("memory-list")["memories"] if n.get("options"))

    def test_two_enrollments_reach_private_evaluation_without_promoting_unknown_risk(self):
        cutoff = int(time.time())
        with patch.object(time, "time", return_value=cutoff-8):
            self.begin()
        with patch.object(time, "time", return_value=cutoff-5):
            self.choice()
        ChannelTasks(self.db).pause(self.goal)
        self.envelope["requestId"] = self.policy["authorization"]["requestId"] = "new-request"
        self.rule.update(request="new-request", envelope=host.intent_entry.digest(self.envelope))
        self.spec.update(document="d2", family="f2")
        self.finish()
        self.choice()
        self.command("accept " + self.command("results")["token"] + " isolated evidence")
        with patch.object(time, "time", return_value=int(time.time())+2):
            report = cli.evaluate(self.path, self.goal, cutoff, int(time.time()))
        summary = report["metrics"]["candidate"]
        self.assertEqual((summary["passed"], summary["interruptions_per_pass"], summary["rework_rate"]), (1, 0, 0))
        self.assertIsNone(report["selected"])
        self.assertIn("unknown-safety", report["gate"]["reasons"])
        for private in ("干净重建", "new-request", "isolated evidence", "owner:"):
            self.assertNotIn(private, str(report))

    def test_verified_signature_in_window_with_two_owner_interruptions(self):
        self.finish()
        self.choice()
        store = ChannelTasks(self.db)
        question = store.add_attention("question", "私密问题", self.goal)
        store.answer_question(question["id"], "私密答案")
        approval = store.add_attention("approval", "私密审批", self.goal)
        store.decide_approval(approval["id"], True)
        store.add_attention("reply", "普通通知", self.goal)
        signed = int(time.time()) + 5
        stamp = datetime.fromtimestamp(signed, timezone.utc).isoformat(timespec="seconds")
        before, = self.cases(signed-1)
        self.assertIsNone(before.passed)
        token = self.command("results")["token"]
        with patch("channel_tasks_ops._now", return_value=stamp), patch.object(time, "time", return_value=signed):
            self.command("accept " + token + " isolated evidence")
        self.assertEqual(self.cases(signed-1), [before])
        batch = self.cases(signed)
        case, = batch
        self.assertIs(case.passed, True)
        self.assertIs(case.rework, False)
        report = learning._report(batch, {case.event: (None, None)}, [])
        self.assertEqual((report["passed"], report["interruptions_per_pass"], report["rework_rate"]), (1, 2, 0))
        self.assertNotIn("私密", str((case, report)))
        with patch.object(ChannelTasks, "mobile_events_since", return_value={"resetRequired": True}):
            incomplete, = self.cases(signed)
            self.assertTrue(incomplete.passed)
            self.assertIsNone(incomplete.interruptions)
            summary = learning._report([incomplete], {case.event: (None, None)}, [])
            self.assertIsNone(summary["interruptions_per_pass"])
        step = store.get_task(self.goal)["goalContract"]["stepIds"]["a"]
        run = store.get_task(step)["textExecution"]
        receipt = self.root / "resource-receipts" / (run["invocation"] + ".json")
        receipt.write_text(json.dumps(dict(json.loads(receipt.read_text()), output="tampered")))
        with self.assertRaises(PermissionError):
            batch.assert_current()
        changed, = self.cases(signed)
        self.assertEqual((changed.passed, changed.rework, changed.interruptions), (None, None, None))

    def test_only_current_uninfluenced_correction_becomes_one_personal_candidate(self):
        self.begin()
        ref = self.choice()
        ids = host._ids(self.rule, self.version)
        self.assertFalse(learning.corrections(self.db, **ids))
        now = int(time.time())
        with patch.object(time, "time", return_value=now+1):
            self.api("memory-correct", ref=ref, version=1, text="复用缓存")
        with patch.object(time, "time", return_value=now):
            self.assertFalse(learning.corrections(self.db, **ids))
        with patch.object(time, "time", return_value=now+2):
            result = learning.corrections(self.db, **ids)
            self.assertEqual(result, learning.corrections(self.db, **ids))
            event, = result.values()
            current, = self.cases(now+2)
            self.assertFalse(current.attributed)
            self.assertEqual(event, dict(event=current.event, trigger="user_correction", scope="personal"))
            self.assertFalse(ledger.outcomes(self.db, **ids, learnable=True))
            self.assertFalse(learning.corrections(self.db, **dict(ids, project="other")))
            self.api("memory-withdraw", ref=ref, version=2)
            self.assertFalse(learning.corrections(self.db, **ids))
            self.assertEqual(self.cases(now+2), [])

    def test_revoked_grant_blocks_candidate_before_choice_recall(self):
        self.begin()
        ref = self.choice()
        self.api("memory-correct", ref=ref, version=1, text="复用缓存")
        config = json.loads(self.path.read_text())
        config["goals"] = []
        self.path.write_text(json.dumps(config))
        with patch.object(samples, "_rows", side_effect=AssertionError("private recall")):
            self.assertFalse(learning.corrections(self.db, **host._ids(self.rule, self.version)))

    def test_revealed_advice_never_supplies_candidates(self):
        self.begin()
        self.api("decision-reveal")
        ref = self.choice()
        self.api("memory-correct", ref=ref, version=1, text="复用缓存")
        self.assertFalse(learning.corrections(self.db, **host._ids(self.rule, self.version)))


class Repair(unittest.TestCase):
    setUp = repair.GoalRepairTests.setUp
    tick = repair.GoalRepairTests.tick
    task = repair.GoalRepairTests.task
    factory = repair.GoalRepairTests.factory
    reject = repair.GoalRepairTests.reject

    def test_rejected_then_repaired_only_counts_after_rework(self):
        self.reject()
        self.assertFalse(decision_outcomes._rework([self.task()]))
        self.assertEqual(self.tick()["actions"][0]["action"], "prepare_repair")
        self.verdict = json.dumps(dict(decision="approve", evidence="updated", conditions=[]))
        self.tick()
        self.tick()
        self.assertTrue(decision_outcomes._rework([self.task(), self.task("b")]))
        self.assertIsNone(decision_outcomes._rework([{"textAttemptHistory": None}]))
        candidates = learning.operational(self.db, self.id, authorized=True)
        self.assertEqual(sorted(c["trigger"] for c in candidates.values()), ["review_reject", "task_done"])
