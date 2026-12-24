"""Local, synthetic mechanics only. No model, authority, or public projection."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from decision_record import outcomes, room_feedback, room_outcomes, seal
from decision_rooms import culture, research, display_prediction
from decision_tradeoff import EVIDENCE_RULE, Candidate, Inquiry, CallBudget, Opinion, compare


class Research(TestCase):
    def setUp(self):
        self.a = Candidate("A", 10, 0, True, ("test-a",), "risk", "check")
        self.b = Candidate("B", 0, 10, True, ("test-b",), "risk", "check")
        self.inquiry = Inquiry("compare", "v1", "test")
        self.args = dict(candidates=(self.a, self.b), weights=(0, 10000),
                         inquiry=self.inquiry, budget=CallBudget(10, 1, 4, 1, 2, 2, 1),
                         authorized=True, changes_action=True)

    def test_explicit_missing_source_does_not_rank_or_remove_candidate(self):
        a = replace(self.a, short=20, long=20, evidence=("待验证",))
        b = replace(self.b, short=1, long=1)
        result = compare([a,b], (0,10000))
        self.assertEqual((result["reason"],result["recommendation"],result["feasible"]),
                         ("unknown",None,["A","B"]))
        self.assertEqual(result["evidence_pending"],["A"])
        self.assertEqual([c["short"] for c in result["assessments"]], [None,1])
        self.assertIsNone(compare([a,replace(b,evidence=("ＵＮＫＮＯＷＮ",))], (0,10000))["recommendation"])
        # Known hard limits still exclude an over-budget alternative.
        self.assertEqual(compare([replace(a,eligible=False),b], (0,10000))["recommendation"], "B")
        self.assertEqual(compare([replace(a,evidence=("measured",)),b],(0,10000))["recommendation"],"A")

    def test_pending_opinion_is_not_a_completed_independent_review(self):
        opinion = Opinion(self.inquiry, "external-model", "A", "B", "待验证", "risk", "test")
        result = research(**(self.args | dict(opinions=[opinion],authorized=False)))
        self.assertEqual((result["consultation"]["independent_families"],result["consultation"]["reason"],
                          result["consultation"]["extra"]), (0,"unauthorized",0))
        result = research(**(self.args | dict(opinions=[replace(opinion,evidence="measured")],authorized=False)))
        self.assertEqual((result["consultation"]["independent_families"],result["consultation"]["reason"]), (1,"covered"))

    def test_legacy_advice_is_projected_without_editing_sealed_records(self):
        result=compare([replace(self.a,short=20,long=20),self.b],(0,10000))
        result["assessments"][0]["evidence"]=["待验证"]  # format produced by old comparator
        prediction=dict(professional=result,consultation=dict(reason="stable",extra=0,planned=0,independent_families=0))
        first, plan=display_prediction(prediction,[])
        self.assertEqual((first["reason"],first["recommendation"],plan["reason"]),("unknown",None,"unknown"))
        self.assertEqual((prediction["professional"]["recommendation"],prediction["professional"]["assessments"][0]["short"]),("A",20))
        result=compare([self.a,self.b], (0,10000))
        historical=dict(professional=result,consultation=dict(reason="covered",extra=0,planned=0,independent_families=1))
        _,plan=display_prediction(historical,[])
        self.assertEqual((plan["reason"],plan["independent_families"],plan["extra"]),("sources_unverified",0,0))
        self.assertEqual(historical["consultation"]["independent_families"],1)
        self.assertEqual(display_prediction(dict(historical,evidenceRule=EVIDENCE_RULE),[])[1],
                         historical["consultation"])

    def test_existing_councils_and_family_casing(self):
        steps = [dict(key="work", action="text", seat="planner", effort="max",
                      instruction="compare", dependsOn=[])]
        record = dict(councils={"planner": "peer"}, eligible={"peer": ["text"]},
                      envelope={"maxDispatches": 4})
        query = research(**self.args, council=(steps, record, "work"))
        self.assertEqual(query["consultation"]["reason"], "check")
        self.assertEqual(query["consultation"]["planned"], 0)
        from decision_rooms import deliberate
        query = research(**self.args, council=(deliberate(steps, record), record, "work"))
        self.assertEqual(query["consultation"]["reason"], "pending")
        self.assertEqual(query["consultation"]["planned"], 2)
        opinion = Opinion(self.inquiry, "Model", "A", "B", "fact", "risk", "test")
        opinions = [opinion, replace(opinion, family=" MODEL ")]
        plan = research(**self.args, opinions=opinions)["consultation"]
        self.assertEqual((plan["reason"], plan["independent_families"]), ("covered", 1))
        other = research(**self.args, opinions=opinions, independent_of=("model",))
        self.assertEqual(other["consultation"]["independent_families"], 0)
        self.assertEqual(other["professional"], query["professional"])

    def test_blocked_or_missing(self):
        for change, reason in ((dict(eligible=False), "blocked"), (dict(long=None), "unknown")):
            args = self.args | dict(candidates=[replace(self.a, **change)])
            result = research(**args)
            self.assertEqual(result["consultation"]["reason"], reason)
            self.assertEqual(result["consultation"]["extra"], 0)
            self.assertIsNone(result["professional"]["recommendation"])

    def test_intermediate_winner_and_veto(self):
        mid = replace(self.a, name="C", short=6, long=6)
        result = compare((self.a, self.b, mid), (0, 10000))
        self.assertEqual(result["boundaries"], [
            dict(before="A", after="C", weight="2/5"),
            dict(before="C", after="B", weight="3/5")])
        self.assertNotIn("crossover", result)
        veto = compare((self.a, self.b, replace(mid, veto="failed")), (0, 10000))
        self.assertEqual(veto["feasible"], ["A", "B"])
        self.assertEqual(veto["crossover"], "1/2")
        self.assertEqual(veto["assessments"][-1]["veto"], "failed")

    def test_cultural_projection_and_withdrawal(self):
        view = dict(method="method", source="source", version=1, basis="basis",
                    limitations="limits", interpretation="A", disagreement="B")
        args = dict(enabled=True, materials=[dict(view, raw="private")])
        baseline = research(**self.args)
        for expected, overrides in ((None, dict(enabled=False)), ("A", {}),
                                    ("B", dict(materials=[dict(view, interpretation="B")])),
                                    (None, dict(materials=[]))):
            actual = culture(**(args | overrides))
            if expected is None:
                self.assertIsNone(actual)
            else:
                self.assertTrue(actual["advisory_only"])
                self.assertNotIn("private", str(actual))
                self.assertEqual(actual["views"][0]["interpretation"], expected)
            self.assertEqual(baseline, research(**self.args))
        for key in ("source", "version", "basis", "method", "limitations", "interpretation"):
            self.assertIsNone(culture(enabled=True, materials=[dict(view, **{key: None})]))

    def test_private_nonchoice_signals(self):
        with TemporaryDirectory() as folder:
            db = Path(folder) / "ledger"
            ids = dict(subject="person", project="project", request_id="req", version="1")
            seal(db, **ids, input_version="in", policy_version="v", now=1, samples=[],
                 options=["A", "B"], risks=[], recommendation=None, action_allowed=False,
                 stop_reason="unknown", reopen="evidence")
            params = dict(**ids, source="private-source", source_version=1, now=5)
            for track, verdict in (("culture", "helpful"), ("professional", "refuted")):
                args = dict(**params, track=track, outcome=verdict, event_id="private-event")
                self.assertTrue(room_feedback(db, **args))
                self.assertFalse(room_feedback(db, **args))
                signals = room_outcomes(db, **params, track=track)
                self.assertEqual([r["outcome"] for r in signals], [verdict])
                self.assertNotIn("private", str(signals))
                for change in (dict(now=4), dict(source_version=2), dict(project="other")):
                    self.assertEqual(room_outcomes(db, **(params | change), track=track), [])
            self.assertEqual(outcomes(db, **ids), [])
            with self.assertRaises(ValueError):
                room_feedback(db, **dict(args, outcome="helpful"))
            self.assertNotIn(b"private-", next((db.parent/".decisions").glob("*.sqlite")).read_bytes())


class ConsultationPlan(TestCase):
    def test_shared_planner_limits_and_reserved_keys(self):
        from decision_rooms import deliberate
        from decision_tradeoff import council_count
        steps = [dict(key=k, action="text", seat="planner", effort="max",
                      instruction="compare", dependsOn=[]) for k in ("one", "two")]
        record = dict(councils={"planner": "peer"}, eligible={"peer": ["text"]},
                      envelope={"maxDispatches": 10})
        self.assertEqual(len(deliberate(steps, record)), 6)
        plan = dict(reason="pending", extra=0, independent_families=0, planned=2)
        limited = dict(record, consultation=plan)
        result = deliberate(steps, limited)
        self.assertEqual(len(result), 4)
        self.assertEqual(record["envelope"]["maxDispatches"], 10)
        self.assertEqual(council_count(result, record, "one"), 2)
        for change in (dict(reason="stable"), dict(reason="covered"), dict(reason="limit"),
                       dict(planned=1), dict(extra=1), dict(independent_families=1)):
            self.assertEqual(deliberate(steps, dict(record, consultation=plan | change)), steps)
        with self.assertRaises(ValueError):
            deliberate(result, {})
        replan = dict(replanContext=dict(previousSteps=result))
        self.assertEqual(deliberate(result, replan), result)
        with self.assertRaises(ValueError):
            deliberate([dict(result[0], instruction="rewrite")], replan)
