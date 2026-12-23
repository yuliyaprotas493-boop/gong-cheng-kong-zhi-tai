"""Exercise the registered consultation with real local proofs and offline adapters."""
import json
import unittest
from unittest.mock import patch

import goal_runner
import goal_wakeup
from channel_tasks import ChannelTasks
from test_model_resources import Fake
import test_real_councils as fixture
import research_evidence


class Consultation(unittest.TestCase):
    setUp = fixture.Councils.setUp
    begin = fixture.Councils.begin
    intake = fixture.Councils.intake
    api = fixture.Councils.api
    prompts = fixture.Councils.prompts
    factory = fixture.Councils.factory
    configure = fixture.Councils.configure
    verify = fixture.Councils.verify
    wake_to_delivery = fixture.Councils.wake_to_delivery

    def counts(self):
        report = self.api("detail")["brain"]["thought"]["consultation"]
        self.assertEqual(report["planned"], sum(report[k] for k in ("unsent", "sent", "replied", "unknown")))
        self.assertTrue(all(type(n) is int for n in report.values()))
        return report

    def advance(self, **behavior):
        tick = goal_runner.tick
        with patch.object(goal_runner, "tick", side_effect=lambda *a, **kw: tick(
                *a, **kw, factory=lambda source, cwd: Fake(source, behavior))):
            self.assertEqual(goal_wakeup.cycle(self.path)["state"], "action_processed")

    def test_suggestion_without_approved_pair_does_not_claim_work(self):
        self.configure(peer=False)
        self.verify("no_peer")
        self.assertFalse(any(self.counts().values()))

    def test_nonresponse_and_response_without_valid_opinion_are_distinct(self):
        self.configure()
        self.verify("pending", 2)
        self.assertEqual(self.counts(), dict(planned=2, unsent=2, sent=0, replied=0, unknown=0, verifiedPairs=0))
        self.advance(prompt_error={"message":"private"})
        self.assertEqual(self.counts(), dict(planned=2, unsent=1, sent=1, replied=0, unknown=0, verifiedPairs=0))
        self.advance(raise_after_prompt=True)
        self.assertEqual(self.counts(), dict(planned=2, unsent=0, sent=1, replied=0, unknown=1, verifiedPairs=0))

    def test_legacy_unsealed_response_is_unknown(self):
        self.configure()
        self.verify("pending", 2)
        self.advance(prompt_error={"message": "private"})
        self.assertEqual(self.counts()["sent"], 1)
        store = ChannelTasks(self.db)
        ids = store.get_task(self.goal)["goalContract"]["stepIds"]
        store._task_ref(ids["opinion_0_a"])["textExecution"].pop("reconciliationDigest")
        store.save()
        result = self.counts()
        self.assertEqual((result["unknown"], result["sent"]), (1, 0))

    def test_timeout_cannot_be_rewritten_as_sent(self):
        self.configure()
        self.verify("pending", 2)
        self.advance(raise_after_prompt=True)
        before = self.counts()
        self.assertEqual((before["unknown"], before["sent"]), (1, 0))
        store = ChannelTasks(self.db)
        ids = store.get_task(self.goal)["goalContract"]["stepIds"]
        run = store.get_task(ids["opinion_0_a"])["textExecution"]
        path = self.root / "resource-receipts" / (run["invocation"] + ".json")
        receipt = json.loads(path.read_text())
        receipt["attempts"][-1].update(state="response_received", elapsedMs=2)
        path.write_text(json.dumps(receipt))
        self.assertEqual(self.counts(), before)

    def test_valid_reply_then_independent_review_and_tamper(self):
        self.configure()
        self.verify("pending", 2)
        self.advance()
        self.assertEqual(self.counts(), dict(planned=2, unsent=1, sent=0, replied=1, unknown=0, verifiedPairs=0))
        self.wake_to_delivery()
        self.assertEqual(self.counts(), dict(planned=2, unsent=0, sent=0, replied=2, unknown=0, verifiedPairs=1))
        store = ChannelTasks(self.db)
        ids = store.get_task(self.goal)["goalContract"]["stepIds"]
        run = store.get_task(ids["opinion_0_a"])["textExecution"]
        path = self.root / "resource-receipts" / (run["invocation"] + ".json")
        path.write_text(json.dumps(dict(json.loads(path.read_text()), output="changed")))
        self.assertEqual(self.counts(), dict(planned=2, unsent=0, sent=0, replied=1, unknown=1, verifiedPairs=0))

    def test_preflight_refusal_is_unsent_and_missing_proof_is_unknown(self):
        self.configure()
        self.verify("pending", 2)
        self.advance(preflight={"message": "blocked"})
        self.assertEqual(self.counts()["unsent"], 2)
        store = ChannelTasks(self.db)
        ids = store.get_task(self.goal)["goalContract"]["stepIds"]
        run = store.get_task(ids["opinion_0_a"])["textExecution"]
        path = self.root / "resource-receipts" / (run["invocation"] + ".json")
        path.write_text("{}")
        self.assertEqual(self.counts()["unknown"], 1)

    def test_in_flight_intent_is_not_delivery(self):
        self.configure()
        self.verify("pending", 2)
        seen = []
        import model_resources
        send = model_resources._send
        def before_send(*args):
            seen.append(self.counts())
            return send(*args)
        with patch.object(model_resources, "_send", side_effect=before_send):
            self.advance()
        self.assertEqual(seen, [dict(planned=2, unsent=1, sent=0, replied=0, unknown=1, verifiedPairs=0)])

    def test_withdrawn_approval_cannot_reuse_old_config(self):
        self.configure()
        self.verify("pending", 2)
        config = goal_wakeup.read_config(self.path)
        self.path.write_text(json.dumps(dict(config, goals=[])))
        self.assertEqual(research_evidence.project(config, self.row, 2)["unknown"], 2)
