"""B2 offline shadow forecasts and professional comparison."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from decision_observer import observe, import_choice
from decision_record import feedback
from decision_tradeoff import Candidate, CallBudget, Inquiry, Opinion, compare, council_count
from scoped_memory import Fact, Scope, ScopedMemory


class ObserverTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.db = Path(home.name) / "ledger"
        self.a = Candidate("A", 5, 2, True, ("bench@1",), "cost", "cheaper")
        self.b = Candidate("B", 3, 5, True, ("measure@3",), "latency", "faster")
        self.inquiry = Inquiry("maintenance", "e1", "engineering")
        self.budget = CallBudget(20, 6, 8, 6, 7, 3, 2)
        self.scope = Scope("owner", "p", "planner", "choice-history", 1, "personal")
        self.memory = ScopedMemory()
        self.memory.grant(self.scope, expires_at=1000)
        self.ids = dict(subject="owner", project="p", request_id="current", version="1")
        self.args = dict(**self.ids, input_version="r1", policy_version="v1", now=100,
                         memory=self.memory, scope=self.scope, refs=("1", "2", "3", "4"),
                         domain="engineering", context="mobile", candidates=(self.a, self.b),
                         weights=(5000, 8000), inquiry=self.inquiry, budget=self.budget)

    def test_legacy_source_unverified_read_does_not_rewrite_private_observation(self):
        import decision_observer as observer
        import decision_tradeoff as tradeoff
        from decision_record import _identity, _open
        from decision_rooms import display_prediction
        a=replace(self.a,short=20,long=20,evidence=("待验证",))
        # Recreate the exact legacy behavior through the ordinary private seal.
        with patch.object(tradeoff,"known_source",return_value=True), patch.object(observer,"EVIDENCE_RULE",None):
            old=self.read(candidates=(a,self.b))
        self.assertEqual(old["recommendation"],"A")
        path,key=_identity(self.db,**self.ids)
        def stored():
            with _open(path) as conn:
                return conn.execute("SELECT body,sealed FROM decisions WHERE key=?",(key,)).fetchone()
        original=stored()
        professional,plan=display_prediction(json.loads(original[0])["prediction"])
        self.assertEqual((professional["recommendation"],professional["reason"],plan["independent_families"]),
                         (None,"unknown",0))
        self.assertEqual(stored(),original)
        new=self.read(version="2",candidates=(a,self.b))
        self.assertEqual((new["recommendation"],new["stop_reason"]),(None,"unknown"))
        self.assertEqual(new["prediction"]["evidenceRule"],tradeoff.EVIDENCE_RULE)
        self.assertEqual(stored(),original)

    def test_legacy_stable_opinion_count_is_not_verified_by_stable_ranking(self):
        import decision_observer as observer
        import decision_tradeoff as tradeoff
        from decision_record import _identity, _open
        from decision_rooms import display_prediction
        a,b=replace(self.a,short=10,long=0),replace(self.b,short=0,long=10)
        opinion=Opinion(self.inquiry,"peer","A","B","待验证","risk","test")
        args=dict(candidates=(a,b), weights=(0,3000), opinions=[opinion])
        with patch.object(tradeoff,"known_source",return_value=True), patch.object(observer,"EVIDENCE_RULE",None):
            old=self.read(**args)
        self.assertEqual((old["recommendation"],old["prediction"]["consultation"]["independent_families"]),("A",1))
        path,key=_identity(self.db,**self.ids)
        def stored():
            with _open(path) as conn:
                return conn.execute("SELECT body,sealed FROM decisions WHERE key=?",(key,)).fetchone()
        original=stored()
        professional,plan=display_prediction(json.loads(original[0])["prediction"])
        self.assertEqual((professional["recommendation"],plan["reason"],plan["independent_families"]),("A","stable",0))
        new=self.read(version="2",**args)
        self.assertEqual(new["prediction"]["consultation"]["independent_families"],0)
        self.assertEqual(stored(),original)

    def sample(self, ref, choice, **changes):
        event = dict(source="user", scope="project", shown=[], event_id=ref, request_id=ref,
                     options=["A", "B"], domain="engineering", context="mobile",
                     choice=choice, effective_at=1, known_at=1) | changes
        self.memory.put(self.scope, Fact(ref, 1, json.dumps(event), "choices",
                                        valid_from=event["effective_at"], known_at=event["known_at"]))

    def read(self, **changes):
        return observe(self.db, **(self.args | changes))

    def test_observation_replay_and_conflict(self):
        self.sample("1", "A")
        self.sample("2", "A")
        first = self.read()
        self.assertEqual(first["prediction"]["personal"]["choice"], "A")
        self.assertEqual(first["recommendation"], "B")
        self.assertFalse(first["action_allowed"])
        self.assertFalse(self.db.exists())
        feedback(self.db, **self.ids, event_id="answer", scope="project", choice="B",
                 source="user", now=101)
        self.sample("3", "B", known_at=101)
        self.sample("4", "B", effective_at=120)
        self.assertEqual(self.read(now=125, as_of=100), first)
        self.assertEqual(self.read(now=125), first)
        self.assertEqual(self.read(version="2", now=125)["prediction"]["personal"]["choice"], None)
        self.memory.revoke(self.scope)
        with self.assertRaises(PermissionError):
            self.read(now=125, as_of=100)

    def test_import_respects_original_audience_and_exposure(self):
        from decision_record import advice_seen

        self.read()
        feedback(self.db, **self.ids, event_id="user", source="user", choice="B", scope="project", now=101)
        for change in (dict(seat="other"), dict(generation=2)):
            with self.subTest(**change):
                alternate = replace(self.scope, **change)
                memory = ScopedMemory()
                memory.grant(alternate, expires_at=1000)
                self.assertIsNone(import_choice(self.db, **self.ids, event_id="user",
                                                memory=memory, scope=alternate, now=102))
        ids = dict(self.ids, request_id="exposed")
        self.read(request_id=ids["request_id"])
        advice_seen(self.db, **ids, mark=True)
        feedback(self.db, **ids, event_id="reply", source="user", choice="A", scope="project", now=101)
        self.assertIsNone(import_choice(self.db, **ids, event_id="reply", memory=self.memory,
                                        scope=self.scope, now=102))

    def test_granted_feedback_import_and_withdrawal(self):
        refs = []
        for request, scope in (("r1", "project"), ("r2", "project"), ("r3", "once")):
            first = self.read(request_id=request)
            ids = dict(self.ids, request_id=request)
            feedback(self.db, **ids, event_id=request, source="user", choice="B", scope=scope, now=101)
            ref = import_choice(self.db, **ids, event_id=request, memory=self.memory,
                                scope=self.scope, now=102)
            if scope == "once":
                self.assertIsNone(ref)
            else:
                refs.append(ref)
                source = first["key"]
        result = self.read(now=103, refs=refs)
        self.assertEqual(result["prediction"]["personal"]["choice"], "B")
        self.memory.withdraw_source(self.scope, source)
        with self.assertRaises(ValueError):
            self.read(now=104, refs=refs)
        clean = self.read(now=104, refs=refs, version="2")
        self.assertIsNone(clean["prediction"]["personal"]["choice"])

    def test_unknown_and_attribution(self):
        self.sample("1", "A", shown=["A"])
        self.sample("2", "A", domain="art")
        self.sample("3", "A", source="model")
        self.sample("4", "A", request_id="current")
        result = self.read()["prediction"]["personal"]
        self.assertEqual((result["examples"], result["probability"]), (0, None))

    def test_dedup_correction_and_counterexample(self):
        self.sample("1", "A")
        self.sample("2", "A", event_id="1", request_id="1")
        self.sample("3", "B", context="desktop")
        self.sample("4", "B", request_id="1", known_at=105)
        personal = self.read()["prediction"]["personal"]
        self.assertEqual((personal["examples"], personal["counterexamples"]), (2, 1))
        self.assertEqual(personal["choice"], "A")
        self.assertEqual(self.read(version="2", now=106)["prediction"]["personal"]["choice"], "B")

    def test_interval_and_veto(self):
        pair = (self.a, self.b)
        self.assertEqual(compare(pair, (3000, 3999))["recommendation"], "A")
        self.assertEqual(compare(pair, (4001, 5000))["recommendation"], "B")
        self.assertEqual(compare(pair, (3000, 5000))["crossover"], "2/5")
        self.assertIsNone(compare(pair, (4000, 4000))["recommendation"])
        for change in (dict(veto="failed benchmark"), dict(eligible=False)):
            self.assertEqual(compare((self.a, replace(self.b, **change)), (5000, 8000))
                             ["recommendation"], "A")
        self.assertEqual(compare((self.a, replace(self.b, long=None)), (5000, 8000))
                         ["reason"], "unknown")
        with self.assertRaises(ValueError):
            replace(self.a, eligible=1)
        with self.assertRaises(ValueError):
            compare(pair, (1, 10001))

    def plan(self, version="1", **changes):
        args = dict(weights=(3000, 5000), authorized=True, changes_action=True) | changes
        return self.read(version=version, **args)["prediction"]["consultation"]

    def test_zero_one_and_limit(self):
        self.assertEqual(self.plan(changes_action=False)["extra"], 0)
        self.assertEqual(self.plan("2")["extra"], 1)
        self.assertEqual(self.plan("3", budget=replace(self.budget, used=8))["reason"], "limit")
        self.assertEqual(self.plan("4", authorized=False)["extra"], 0)
        self.assertEqual(self.plan("5", weights=(5000, 8000))["extra"], 0)
        self.assertEqual(self.plan("6", budget=replace(self.budget, decision_limit=6))["extra"], 0)

    def test_correlated_opinions_and_existing_council(self):
        opinion = Opinion(self.inquiry, "family", "A", "B", "test", "risk", "failure")
        reuse = self.plan(opinions=(opinion, opinion))
        self.assertEqual((reuse["extra"], reuse["independent_families"]), (0, 1))
        self.assertEqual(self.plan("2", opinions=(opinion,), independent_of=("family",))["extra"], 1)
        other = replace(opinion, inquiry=replace(self.inquiry, evidence_version="e2"))
        self.assertEqual(self.plan("3", opinions=(other,))["extra"], 1)
        steps = [dict(key="work", action="text", seat="planner", effort="max",
                      instruction="compare", dependsOn=[])]
        record = dict(councils={"planner": "peer"}, eligible={"peer": ["text"]},
                      envelope={"maxDispatches": 4})
        count = council_count(steps, record, "work")
        self.assertEqual((count, steps[0]["dependsOn"]), (0, []))
        from decision_rooms import deliberate
        count = council_count(deliberate(steps, record), record, "work")
        self.assertEqual(count, 2)
        self.assertEqual(self.plan("4", planned=count)["reason"], "pending")
