import json
import time
import unittest

import delegated_goal as host
import goal_wakeup as wake
import spend_account as account
import test_goal_planner as fixture
from test_budgeted_elastic import prices
from channel_tasks import ChannelTasks


class Mandate(unittest.TestCase):
    factory = fixture.GoalPlannerTests.factory
    prompts = fixture.GoalPlannerTests.prompts

    def setUp(self):
        fixture.GoalPlannerTests.setUp(self)
        self.path = self.root/"wake.json"
        self.path.write_text(json.dumps(dict(version=1, db=str(self.db), dataDir=str(self.root), goals=[])))
        self.rule = dict(subject="甲", project="研究", ledger=str(self.db), root=str(self.root),
                         channel="work", request="request1", generation=1, risk="text-only",
                         envelope=host.digest(self.envelope), actions=["research", "document"],
                         unit="CNY", cap=100, expires=int(time.time())+600, mode="execute", families=[])
        book = prices(200, ("oc", "oc/model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, self.envelope), capMicros=100)])
        account.configure(self.root, book, expected_revision=0)

    def commission(self):
        return host.commission(self.path, "work", self.envelope, current=lambda: self.rule,
                               factory=self.factory)

    def test_replay_and_recovery(self):
        first = self.commission()
        self.assertEqual(first["state"], "enrolled")
        self.assertEqual(first, self.commission())
        config = wake.read_config(self.path)
        row = config["goals"].pop()
        self.path.write_text(json.dumps(config))
        self.assertEqual(first, self.commission())
        self.assertEqual(len(self.prompts()), 1)
        self.assertTrue(host.live(config, row, ChannelTasks(self.db).get_task(first["goalId"])))
        config["goals"] = [row]
        row["delegation"]["mode"] = "pause"
        self.path.write_text(json.dumps(config))
        self.assertEqual(wake.inspect_goal(config, row), "authorization_changed")
        self.assertEqual(wake.advance_goal(config, row, config_path=self.path)["actions"][0]["state"], "requires_recheck")
        self.assertEqual(len(self.prompts()), 1)

    def test_no_grant_no_planning(self):
        for change in (dict(mode="suggest"), dict(expires=1), dict(cap=90), dict(channel="x")):
            original = self.rule
            self.rule = dict(original, **change)
            result = self.commission()
            self.assertEqual(result["state"], "needs_decision")
            self.assertEqual(result, self.commission())
            self.rule = original
        self.assertEqual(self.clients, [])

    def test_proposal_cannot_grant_capability(self):
        self.rule["actions"] = ["research"]
        self.assertEqual(self.commission()["state"], "needs_decision")
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])
        self.assertEqual(len(self.prompts()), 1)

    def test_delegation_to_independent_evidence(self):
        from unittest.mock import patch
        import goal_runner as gr
        import test_goal_review as review
        import test_model_resources as models
        import resource_config as cfg
        import mobile_goal
        sources, _, _, rev = cfg.snapshot(self.root, gr.mr)
        sources["sources"].append(models.policy("cx", "codex", "review", "cx-model"))
        rev = cfg.change(self.root, gr.mr, rev, sources=sources)
        cfg.change(self.root, gr.mr, rev, seat="menxia.1",
                   bindings=[models.binding("cx", "codex", "cx-model")])
        book = prices(200, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=account.scope(self.db, self.envelope), capMicros=100)])
        account.configure(self.root, book, expected_revision=1)
        self.rule["families"] = [["oc", "OpenCode", "oc/model", "sim-a"],
                                 ["cx", "Codex", "cx-model", "sim-b"]]
        goal = self.commission()["goalId"]
        self.verdict = json.dumps(dict(decision="approve", evidence="checked", conditions=[]))
        self.behaviors = {}
        tick = gr.tick
        def simulated(*args, **kw):
            return tick(*args, **kw, factory=lambda *a: review.GoalReviewTests.factory(self, *a))
        with patch.object(gr, "tick", side_effect=simulated):
            for _ in range(6):
                self.assertEqual(wake.cycle(self.path)["state"], "action_processed")
        row = wake.read_config(self.path)["goals"][0]
        def command(text):
            return mobile_goal.execute(self.path, goal, row["authorizationDigest"], text, owner=True)
        result = command("results")
        self.assertTrue(result["verified"])
        self.assertEqual(gr.status(self.db, goal)["phase"], "waiting_user_acceptance")
        self.assertEqual(account.status(self.root)["heldMicros"], 50)
        command("accept " + result["token"] + " isolated test only")
        self.assertEqual(gr.status(self.db, goal)["phase"], "user_accepted")
