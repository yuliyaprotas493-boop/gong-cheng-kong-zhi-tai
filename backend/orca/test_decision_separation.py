"""Check real host intake and learning paths with temporary ledgers and local clients."""
import time
import unittest
from unittest.mock import patch

import decision_host as host
import decision_samples
import goal_wakeup
import test_decision_host as fixture


class DecisionSeparation(unittest.TestCase):
    setUp = fixture.Chain.setUp
    factory = fixture.Chain.factory
    prompts = fixture.Chain.prompts
    begin = fixture.Chain.begin
    intake = fixture.Chain.intake
    api = fixture.Chain.api

    def test_cultural_source_cannot_certify_professional_assessments(self):
        self.spec["culture"]["materials"][0]["source"] = "资料Ａ"
        self.spec["candidates"][0]["evidence"] = ["实测", " 资料a "]
        for mode, command in (("execute", "plan"), ("suggest", "plan"),
                              ("discuss", "commission"), ("execute", "commission")):
            with self.subTest(mode=mode, command=command):
                self.spec["mode"] = mode
                with self.assertRaisesRegex(ValueError, "cultural material"):
                    self.intake(command)
        self.assertFalse(self.prompts())
        self.assertFalse(goal_wakeup.read_config(self.path)["goals"])
        self.assertFalse(decision_samples.cases(self.db, host._scope(self.rule), int(time.time()))._missing)

    def test_relabelled_advice_cannot_veto_or_cover_an_inquiry(self):
        candidate = self.spec["candidates"][0]
        candidate["veto"] = "文化注解"
        with self.assertRaisesRegex(ValueError, "cultural material"):
            self.intake("plan")
        del candidate["veto"]
        self.spec["safety"] = dict(source="传统资料", version=2, critical=False,
                                   mustEscalate=False, escalated=False)
        with self.assertRaisesRegex(ValueError, "cultural material"):
            self.intake("plan")
        del self.spec["safety"]
        inquiry = dict(question="编译策略", evidence_version=self.rule["envelope"], purpose="工程")
        self.spec["opinions"] = [dict(inquiry=inquiry, family="previous", recommendation="复用缓存",
                                      alternative="干净重建", evidence="传统资料", unknown="跨机", reconsider="换机")]
        self.spec["culture"]["enabled"] = False
        with self.assertRaisesRegex(ValueError, "cultural material"):
            self.intake()
        self.assertFalse(self.prompts())

    def test_agreeing_interpretation_never_becomes_independent_training(self):
        self.spec["culture"]["materials"][0]["interpretation"] = "干净重建"
        self.begin()
        self.api("decision-reveal")
        rooms = self.api("detail")["brain"]["rooms"]
        self.assertEqual(rooms["professional"]["recommendation"], "复用缓存")
        self.assertTrue(self.api("decision-feedback", track="culture", source="传统资料",
                                 sourceVersion=2, outcome="helpful")["updated"])
        scope = host._scope(self.rule)
        now = int(time.time()) + 2
        self.assertFalse(decision_samples.cases(self.db, scope, now))
        with patch("time.time", return_value=now):
            self.api("decision-choice", once=False, choice="干净重建")
        case, = decision_samples.cases(self.db, scope, now + 1)
        self.assertTrue(case.influenced)
        self.assertFalse(case.usable_history)
        self.assertFalse(decision_samples.history(self.db, scope, now + 1)[1])

    def _reject_second_import(self, once):
        from decision_observer import import_choice
        from scoped_memory import ScopedMemory

        self.begin()
        now = int(time.time()) + 2
        with patch("time.time", return_value=now):
            self.api("decision-choice", once=once, choice="干净重建")
            self.assertIn("professional", self.api("detail")["brain"]["rooms"])
        ids = host._ids(self.rule, self.version)
        host.ledger.feedback(self.db, **ids, event_id="another", choice="复用缓存", source="user",
                             scope="project", now=now)
        memory, scope = ScopedMemory(), host._scope(self.rule)
        memory.grant(scope, expires_at=now+60)
        self.assertIsNone(import_choice(self.db, **ids, event_id="another", memory=memory,
                                        scope=scope, now=now+1))
        self.assertEqual(host.ledger.outcomes(self.db, **ids, learnable=True), [])
        choices = decision_samples.cases(self.db, scope, now+1)
        self.assertEqual([c.choice for c in choices], [] if once else ["干净重建"])

    def test_once_cannot_be_relabelled_by_legacy_import(self):
        self._reject_second_import(True)

    def test_project_choice_cannot_be_duplicated_by_legacy_import(self):
        self._reject_second_import(False)
