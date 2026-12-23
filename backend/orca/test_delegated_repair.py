"""Exact host mandate, real local ledgers, simulated construction and review clients."""
import json
import unittest
from unittest.mock import patch

import delegated_goal
import goal_review
import test_owner_evidence as fixture
from channel_tasks import BlockedError


class DelegatedRepair(unittest.TestCase):
    setUp = fixture.OwnerEvidence.setUp
    begin = fixture.OwnerEvidence.begin
    intake = fixture.OwnerEvidence.intake
    api = fixture.OwnerEvidence.api
    prompts = fixture.OwnerEvidence.prompts
    factory = fixture.OwnerEvidence.factory

    def enroll(self, limit=1, budget=100):
        if limit is not None:
            self.rule["repairLimit"] = limit
        sources, _, _, rev = fixture.cfg.snapshot(self.root, fixture.gr.mr)
        sources["sources"].append(fixture.models.policy("cx", "codex", "review", "cx-model"))
        rev = fixture.cfg.change(self.root, fixture.gr.mr, rev, sources=sources)
        fixture.cfg.change(self.root, fixture.gr.mr, rev, seat="menxia.1",
                           bindings=[fixture.models.binding("cx", "codex", "cx-model")])
        book = fixture.prices(200, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
        book["scopeLimits"] = dict(version=1, requests=[
            dict(scope=fixture.account.scope(self.db, self.envelope), capMicros=budget)])
        fixture.account.configure(self.root, book, expected_revision=1)
        self.begin()
        self.assertEqual(self.row["repairLimit"], limit or 0)
        self.behaviors = {}

    def cycle(self, decision="approve"):
        self.verdict = json.dumps(dict(decision=decision, evidence="checked",
                                       conditions=["add evidence"] if decision == "conditional" else []))
        tick = fixture.gr.tick

        def simulated(*args, **kw):
            return tick(*args, **kw, factory=lambda *a: fixture.review.GoalReviewTests.factory(self, *a))

        with patch.object(fixture.gr, "tick", side_effect=simulated):
            return fixture.wake.cycle(self.path)["state"]

    def reject(self, verdict="reject"):
        self.assertEqual(self.cycle(), "action_processed")
        self.assertEqual(self.cycle(verdict), "action_processed")

    def test_invalid_limits(self):
        for value in (-1, 4, True, "1", None, 1.0):
            with self.assertRaises(ValueError):
                delegated_goal.validate(dict(self.rule, repairLimit=value))
        for value in (0, 1, 2, 3):
            delegated_goal.validate(dict(self.rule, repairLimit=value))

    def test_unbound_top_level_setting_never_grants_repair(self):
        self.policy["repairLimit"] = 1
        self.enroll(None)
        self.reject()
        self.assertEqual(self.cycle(), "idle")
        config = fixture.wake.read_config(self.path)
        config["goals"][0]["repairLimit"] = 1
        self.path.write_text(json.dumps(config))
        self.assertEqual(self.cycle(), "idle")
        self.assertEqual(len(self.prompts()), 3)

    def test_conditional_does_not_authorize_another_send(self):
        self.enroll()
        self.reject("conditional")
        self.assertEqual(self.cycle(), "idle")
        self.assertFalse(fixture.gr.status(self.db, self.goal)["steps"][0]["repairEligible"])
        self.assertEqual(len(self.prompts()), 3)

    def test_whole_goal_limit_survives_reload_and_second_step_rejection(self):
        self.enroll()
        self.reject()
        step = fixture.gr.status(self.db, self.goal)["steps"][0]
        with self.assertRaises(BlockedError):
            goal_review.prepare_repair(self.db, self.root, step["id"], expected_revision=step["revision"], limit=1)
        for _ in range(4):
            self.assertEqual(self.cycle(), "action_processed")
        self.reject()
        self.assertEqual(self.cycle(), "idle")
        steps = fixture.gr.status(self.db, self.goal)["steps"]
        self.assertEqual([s["repairCount"] for s in steps], [1, 0])
        self.assertFalse(steps[1]["repairEligible"])
        self.assertEqual(len(self.prompts()), 7)

    def test_no_repair_when_review_cannot_be_funded(self):
        self.enroll(budget=40)
        self.reject()
        self.assertIn(self.cycle(), ("idle", "recheck"))
        self.assertEqual(fixture.gr.status(self.db, self.goal)["steps"][0]["repairCount"], 0)
        self.assertEqual(len(self.prompts()), 3)

    def test_two_rejections_on_distinct_steps_share_authorized_limit(self):
        self.enroll(limit=2)
        for _ in range(2):
            self.reject()
            for _ in range(4):
                self.assertEqual(self.cycle(), "action_processed")
        steps = fixture.gr.status(self.db, self.goal)["steps"]
        self.assertEqual([s["repairCount"] for s in steps], [1, 1])
        self.assertTrue(self.api("command", command="results")["canAccept"])
        self.assertEqual(len(self.prompts()), 9)

    def test_prepared_repair_cannot_send_with_rotated_mandate(self):
        self.enroll()
        self.reject()
        self.assertEqual(self.cycle(), "action_processed")
        config = fixture.wake.read_config(self.path)
        row, = config["goals"]
        row["repairLimit"] = row["delegation"]["repairLimit"] = 2
        self.path.write_text(json.dumps(config))
        self.assertEqual(self.cycle(), "idle")
        self.assertEqual(len(self.prompts()), 3)
