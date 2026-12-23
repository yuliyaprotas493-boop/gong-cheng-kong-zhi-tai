"""Owner privacy and choice recovery via actual intake, HTTP handler and SQLite."""
import json
import sqlite3
import time
import unittest
from unittest.mock import patch

import decision_host as host
import decision_samples as samples
import goal_wakeup as wake
import test_decision_host as fixture


class Owner(unittest.TestCase):
    def setUp(self):
        self.c = fixture.Chain()
        self.c.setUp()
        self.addCleanup(self.c.doCleanups)

    def choose(self, once=False):
        return self.c.api("decision-choice", choice="复用缓存", once=once)

    def cases(self):
        return samples.cases(self.c.db, host._scope(self.c.rule), int(time.time()))

    def rooms(self):
        return self.c.api("detail")["brain"]["rooms"]

    def config(self, change):
        cfg = wake.read_config(self.c.path)
        change(cfg["goals"][0])
        self.c.path.write_text(json.dumps(cfg))

    def test_immediate_choice_and_distinct_once(self):
        self.c.begin()
        self.assertEqual(self.rooms()["responseState"], "unanswered")
        self.choose(once=True)
        self.assertEqual(self.rooms()["responseState"], "once")
        self.assertTrue(self.rooms()["responded"])
        self.assertFalse(self.cases())
        with self.assertRaises(ValueError):
            self.c.api("decision-recover")

    def test_project_response_is_not_successful_until_both_stores_commit(self):
        c = self.c
        c.begin()
        original = host.ledger.feedback
        def fault(*args, **kwargs):
            original(*args, **kwargs)
            raise sqlite3.OperationalError("interrupted after private commit")
        with patch.object(time, "time", return_value=int(time.time())+2):
            with patch.object(host.ledger, "feedback", side_effect=fault):
                with self.assertRaisesRegex(sqlite3.OperationalError, "interrupted"):
                    self.choose()
            rooms = self.rooms()
            self.assertFalse(rooms["responded"])
            self.assertTrue(rooms["blind"])
            self.assertEqual(rooms["responseState"], "pending")
            self.assertFalse(self.cases())
            for args in (dict(choice="干净重建"), dict(once=True), dict(version="old")):
                with self.assertRaises(ValueError):
                    c.api("decision-recover", **args)
            c.api("decision-reveal")
            c.api("decision-recover")
            self.assertEqual(self.rooms()["responseState"], "project")
            # Recovery keeps the original pre-reveal choice and attribution.
            self.assertEqual([(v.choice, v.influenced) for v in self.cases()], [("复用缓存", False)])
            note = next(n for n in c.api("memory-list")["memories"] if "options" in n)
            c.api("memory-withdraw", ref=note["id"], version=note["version"])
            self.assertFalse(c.api("decision-recover")["updated"])
            self.assertFalse(self.cases())
            self.assertEqual(self.rooms()["responseState"], "withdrawn")
            self.assertEqual(len(host.ledger.outcomes(c.db, **host._ids(c.rule, c.version))), 1)

    def test_suggestion_then_execution_never_becomes_blind(self):
        c = self.c
        c.spec["mode"] = "suggest"
        self.assertIn("professional", c.intake("plan")["advice"])
        c.spec.update(mode="execute", weights=[20, 8000])
        c.begin()
        self.assertFalse(self.rooms().get("blind", False))
        with patch.object(time, "time", return_value=int(time.time())+2):
            self.choose()
            self.assertTrue(self.cases()[0].influenced)
            self.assertFalse(samples.history(c.db, host._scope(c.rule), int(time.time()))[1])

    def test_advice_and_feedback_writer_race(self):
        c = self.c
        c.begin()
        original = host.ledger.feedback
        def interposed(*args, **kwargs):
            self.assertEqual(kwargs["shown"], ())
            host.ledger.advice_seen(c.db, **host._ids(c.rule, c.version), mark=True)
            return original(*args, **kwargs)
        with (patch.object(time, "time", return_value=int(time.time())+2),
              patch.object(host.ledger, "feedback", side_effect=interposed)):
            self.choose()
            self.assertTrue(self.cases()[0].influenced)

    def test_advice_is_scoped_to_owner_and_project(self):
        c = self.c
        c.spec["mode"] = "discuss"
        c.intake("plan")
        c.rule.update(project="另一个项目")
        c.spec.update(mode="execute")
        c.begin()
        self.assertTrue(self.rooms()["blind"])

    def test_owner_can_withdraw_after_expiration_without_task_access(self):
        c = self.c
        c.begin()
        with patch.object(time, "time", return_value=int(time.time())+2):
            self.choose()
            self.assertTrue(self.cases()[0].attributed)
        with patch.object(time, "time", return_value=c.rule["expires"]+1):
            with self.assertRaisesRegex(ValueError, "delegation changed"):
                c.api("detail")
            with self.assertRaises(ValueError):
                c.api("decision-reveal")
            brief = c.api("memory-list")
            self.assertEqual(set(brief), {"memoryOnly", "memories"})
            self.assertNotIn("文化注解", str(brief))
            self.assertNotIn(c.envelope["originalInput"], str(brief))
            note = next(n for n in brief["memories"] if n.get("options"))
            self.assertEqual(len(samples.history(c.db, host._scope(c.rule), int(time.time()))[1]), 1)
            c.api("memory-withdraw", ref=note["id"], version=1)
            self.assertFalse(samples.history(c.db, host._scope(c.rule), int(time.time()))[1])
            with self.assertRaises(ValueError):
                c.api("command", command="results")

    def test_pause_allows_owner_only_and_scope_change_denies(self):
        c = self.c
        c.begin()
        self.config(lambda r: r["delegation"].update(mode="pause"))
        with self.assertRaises(ValueError):
            c.api("detail")
        note = c.api("memory-list")["memories"][0]
        self.assertTrue(note["withdrawOnly"])
        with self.assertRaises(ValueError):
            c.api("memory-correct", ref=note["id"], version=1, text="替换")
        saved = c.path.read_bytes()
        for change in [lambda r: r["delegation"].update(subject="乙"),
                       lambda r: r["delegation"].update(generation=2),
                       lambda r: r["delegation"].update(project="其他"),
                       lambda r: r.update(enrollmentId="1"*32),
                       lambda r: r.update(approvedPlan="2"*64),
                       lambda r: r.update(authorizationDigest="3"*64)]:
            self.config(change)
            with self.assertRaises(ValueError):
                c.api("memory-list")
            with self.assertRaises(ValueError):
                c.api("memory-withdraw", ref=note["id"], version=1)
            c.path.write_bytes(saved)
        c.api("memory-withdraw", ref=note["id"], version=1)
        self.assertEqual(c.api("memory-list")["memories"], [])

    def test_disable_source_and_withdraw_do_not_replay(self):
        c = self.c
        c.begin()
        c.api("decision-reveal")
        self.assertIn("文化注解", str(self.rooms()))
        c.spec["culture"]["enabled"] = False
        c.policy_path.write_text(json.dumps(c.policy))
        self.assertNotIn("文化注解", str(c.api("detail")))
        with self.assertRaises(ValueError):
            c.api("decision-feedback", track="culture", source="传统资料", sourceVersion=2, outcome="helpful")
        note = c.api("memory-list")["memories"][0]
        c.api("memory-withdraw", ref=note["id"], version=1)
        c.spec["culture"]["enabled"] = True
        c.spec["mode"] = "suggest"
        self.assertIsNone(c.intake("plan")["advice"]["culture"])
        c.spec["mode"] = "execute"
        c.policy_path.write_text(json.dumps(c.policy))
        self.assertNotIn("文化注解", str(c.api("detail")))

    def test_replaced_and_disconnected_culture_sources_are_hidden(self):
        c = self.c
        c.begin()
        c.api("decision-reveal")
        c.spec["culture"]["materials"][0]["interpretation"] = "未经登记的新解读"
        for body in (json.dumps(c.policy), "{", "null"):
            c.policy_path.write_text(body)
            self.assertNotIn("culture", self.rooms())
            self.assertTrue(c.api("detail")["brain"]["memories"][0]["withdrawOnly"])
