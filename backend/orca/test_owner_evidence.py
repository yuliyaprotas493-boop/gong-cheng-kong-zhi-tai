"""Owner and restricted projections over an isolated delegated ledger."""
import json
import time
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import goal_runner as gr
import goal_wakeup as wake
import mobile_goal
import resource_config as cfg
import spend_account as account
import test_decision_host as fixture
import test_goal_review as review
import test_model_resources as models
from test_budgeted_elastic import prices


class OwnerEvidence(unittest.TestCase):
    setUp = fixture.Chain.setUp
    intake = fixture.Chain.intake
    begin = fixture.Chain.begin
    api = fixture.Chain.api
    factory = fixture.Chain.factory
    prompts = fixture.Chain.prompts

    def finish(self, *, mismatch=False):
        if mismatch:
            self.rule["criteria"][1]["contains"] = "not in the simulated output"
        sources, _, _, rev = cfg.snapshot(self.root, gr.mr)
        sources["sources"].append(models.policy("cx", "codex", "review", "cx-model"))
        rev = cfg.change(self.root, gr.mr, rev, sources=sources)
        cfg.change(self.root, gr.mr, rev, seat="menxia.1",
                   bindings=[models.binding("cx", "codex", "cx-model")])
        book = prices(200, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, self.envelope), capMicros=100)])
        account.configure(self.root, book, expected_revision=1)
        self.begin()
        self.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
        self.behaviors = {}
        tick = gr.tick

        def simulated(*args, **kw):
            return tick(*args, **kw, factory=lambda *a: review.GoalReviewTests.factory(self, *a))

        with patch.object(gr, "tick", side_effect=simulated):
            for _ in range(6):
                self.assertEqual(wake.cycle(self.path)["state"], "action_processed")

    def command(self, command):
        return self.api("command", command=command)

    def check_views(self, phase, verified, history=None):
        status = self.command("status")
        self.assertEqual(status, self.command("sync")["status"])
        self.assertEqual(status, self.api("detail")["status"])
        self.assertEqual(status["phase"], phase)
        restricted = mobile_goal.execute(self.path, self.goal, self.row["authorizationDigest"], "status")
        self.assertEqual(restricted["phase"], phase)
        self.assertNotIn("acceptanceSnapshot", restricted)
        view = self.command("results")
        for item in (status, view):
            self.assertIs(item["verified"], verified)
            self.assertIs(item["canAccept"], phase == "waiting_user_acceptance")
            self.assertEqual(item["acceptanceSnapshot"], history)
        self.assertEqual(len(view["results"]), 2 if verified else 0)
        self.assertEqual(len(view["checks"]), 2)
        return view

    def test_mismatch(self):
        self.finish(mismatch=True)
        view = self.check_views("blocked", False)
        self.assertFalse(view["checks"][1]["verified"])
        with self.assertRaises(ValueError):
            self.command("accept " + view["token"] + " bypass")

    def test_signoff_and_current_proof(self):
        self.finish()
        ready = self.check_views("waiting_user_acceptance", True)
        config = wake.read_config(self.path)
        config["goals"][0]["acceptedCostMicros"] = 45
        self.path.write_text(json.dumps(config))
        self.assertEqual(ready, self.command("results"))
        self.command("accept " + ready["token"] + " offline test")
        history = ready["evidenceSnapshot"]
        self.assertTrue(history)
        before = self.db.read_bytes()
        after = self.check_views("user_accepted", True, history)
        self.assertEqual(after["checks"], ready["checks"])
        with self.assertRaises(ValueError):
            self.command("accept " + after["token"] + " again")
        store = ChannelTasks(self.db)
        step = store.get_task(self.goal)["goalContract"]["stepIds"]["a"]
        run = store.get_task(step)["textExecution"]
        for marker in (run, run["autoReview"]):
            path = self.root / "resource-receipts" / (marker["invocation"] + ".json")
            original = path.read_text()
            path.write_text(json.dumps(dict(json.loads(original), output="changed")))
            view = self.check_views("user_accepted", False, history)
            self.assertFalse(any(check["verified"] for check in view["checks"]))
            with self.assertRaises(ValueError):
                self.command("files")
            path.write_text(original)
        self.assertEqual(self.db.read_bytes(), before)
        with patch.object(time, "time", return_value=self.rule["expires"]):
            with self.assertRaises(ValueError):
                self.command("results")
        config["goals"][0]["delegation"]["mode"] = "pause"
        self.path.write_text(json.dumps(config))
        for command in ("status", "sync", "results"):
            with self.assertRaises(ValueError):
                self.command(command)
