"""Offline owner recovery against real local stores and simulated providers."""
import json
import time
import unittest
from unittest.mock import patch

import decision_host as host
import goal_wakeup as wake
import test_owner_evidence as fixture


class Recovery(unittest.TestCase):
    def setUp(self):
        self.c = fixture.OwnerEvidence()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)

    def remove(self):
        cfg = wake.read_config(self.c.path)
        row = cfg["goals"].pop()
        self.c.path.write_text(json.dumps(cfg))
        return row

    def restore(self):
        c = self.c
        count = len(c.prompts())
        first = c.intake()
        self.assertEqual(first["state"], "enrolled")
        self.assertNotIn("decisionProjection", first)
        self.assertEqual(c.intake(), first)
        self.assertEqual(len(c.prompts()), count)
        return wake.read_config(c.path)["goals"][0]

    def note(self):
        return next(n for n in self.c.api("memory-list")["memories"] if n.get("options"))

    def test_recovery_preserves_edits_withdrawals_and_fences_old_requests(self):
        c = self.c
        c.finish()
        c.api("decision-choice", choice="复用缓存", once=False)
        note = self.note()
        token = c.command("results")["token"]
        old = self.remove()
        row = self.restore()
        self.assertNotEqual(row["enrollmentId"], old["enrollmentId"])
        self.assertEqual(self.note(), note)
        rooms = c.api("detail")["brain"]["rooms"]
        self.assertEqual(rooms["responseState"], "project")
        self.assertNotEqual(rooms["version"], c.version)
        with self.assertRaisesRegex(ValueError, "stale decision"):
            c.api("decision-recover")
        with self.assertRaises(ValueError):
            c.command("accept " + token + " stale")
        c.api("memory-correct", ref=note["id"], version=1, text="干净重建")
        self.remove()
        self.restore()
        self.assertEqual(self.note()["text"], "干净重建")
        c.api("memory-withdraw", ref=note["id"], version=2)
        self.remove()
        self.restore()
        rooms = c.api("detail")["brain"]["rooms"]
        self.assertEqual(rooms["responseState"], "withdrawn")
        self.assertFalse(c.api("decision-recover", version=rooms["version"])["updated"])
        self.assertFalse(any(n.get("options") for n in c.api("memory-list")["memories"]))
        view = c.check_views("waiting_user_acceptance", True)
        c.command("accept " + view["token"] + " approved")
        self.assertEqual(c.command("status")["phase"], "user_accepted")

    def test_rebinding_requires_original_authority_and_full_commission(self):
        c = self.c
        c.begin()
        c.api("decision-reveal")
        original = c.path.read_bytes()
        self.remove()
        for change in (dict(subject="乙"), dict(generation=2), dict(project="另一项目"), dict(cap=101)):
            with patch.dict(c.rule, change):
                self.assertEqual(c.intake()["state"], "needs_decision")
                self.assertFalse(wake.read_config(c.path)["goals"])
        with patch.object(host, "_attach", side_effect=OSError("interrupted")):
            self.assertEqual(c.intake()["decisionProjection"], "requires_recheck")
        for action in ("detail", "memory-list", "decision-reveal"):
            with self.assertRaisesRegex(ValueError, "decision enrollment changed"):
                c.api(action)
        with patch.dict(c.spec, document="changed"):
            self.assertEqual(c.intake()["decisionProjection"], "requires_recheck")
        self.restore()
        self.assertFalse(c.api("detail")["brain"]["rooms"].get("blind", False))
        c.path.write_bytes(original)
        self.assertEqual(c.intake()["decisionProjection"], "requires_recheck")
        with self.assertRaisesRegex(ValueError, "decision enrollment changed"):
            c.api("memory-list")
        self.assertEqual(len(c.prompts()), 1)

    def test_pending_response_does_not_grant_feedback_or_cultural_edits(self):
        c = self.c
        c.begin()
        original = host.ledger.feedback

        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError("interrupted")

        with (patch.object(host.ledger, "feedback", side_effect=interrupted),
              self.assertRaisesRegex(OSError, "interrupted")):
            c.api("decision-choice", choice="复用缓存", once=False)
        self.remove()
        self.restore()
        rooms = c.api("detail")["brain"]["rooms"]
        self.assertEqual(rooms["responseState"], "pending")
        self.assertTrue(rooms["blind"])
        c.version = rooms["version"]
        with self.assertRaisesRegex(ValueError, "advice not viewed"):
            c.api("decision-feedback", track="professional", source="professional", sourceVersion=1,
                  outcome="confirmed")
        hidden = c.api("memory-list")["memories"][0]
        with self.assertRaisesRegex(ValueError, "cultural source not visible"):
            c.api("memory-correct", ref=hidden["id"], version=hidden["version"], text="替换")
        self.assertTrue(c.api("decision-recover")["updated"])
        self.assertEqual(self.note()["text"], "复用缓存")

    def check_professional(self, eligible):
        c = self.c
        for candidate in c.spec["candidates"]:
            candidate["eligible"] = eligible
        c.begin()
        feedback = dict(track="professional", source="professional", sourceVersion=1, outcome="confirmed")
        with self.assertRaisesRegex(ValueError, "advice not viewed"):
            c.api("decision-feedback", **feedback)
        c.api("decision-reveal")
        advice = c.api("detail")["brain"]["rooms"]["professional"]
        self.assertEqual(bool(advice["recommendation"]), eligible)
        if eligible:
            self.assertTrue(c.api("decision-feedback", **feedback)["updated"])
            self.assertFalse(c.api("decision-feedback", **feedback)["updated"])
        else:
            with self.assertRaisesRegex(ValueError, "feedback source changed"):
                c.api("decision-feedback", **feedback)
            c.api("decision-feedback", track="culture", source="传统资料", sourceVersion=2, outcome="helpful")
        stored = host.ledger.room_outcomes(c.db, **host._ids(c.rule, c.version), track="professional",
                                           source="professional", source_version=1, now=int(time.time()))
        self.assertEqual(len(stored), int(eligible))

    def test_visible_recommendation_feedback_once(self):
        self.check_professional(True)

    def test_no_feedback_without_recommendation(self):
        self.check_professional(False)
