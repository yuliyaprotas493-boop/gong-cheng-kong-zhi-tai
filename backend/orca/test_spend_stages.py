"""B3. Real planner, dispatcher, review and cross-process account contention."""
import unittest

import goal_runner
import spend_account as account
from spend_stages import Allocation
import test_goal_review as review
import test_goal_planner as planner
import test_spend_limits as shared
from test_budgeted_elastic import prices


def book(scope, **rules):
    raw = prices(500, ("oc", "oc/model", 10), ("cx", "cx-model", 10))
    raw["scopeLimits"] = dict(version=1, requests=[dict(scope=scope, capMicros=40, **rules)])
    return raw


class Construction(unittest.TestCase):
    setUp = review.GoalReviewTests.setUp
    factory = review.GoalReviewTests.factory
    tick = review.GoalReviewTests.tick
    prompts = review.GoalReviewTests.prompts

    def test_review_and_construction_use_one_hold_each_despite_nested_caps(self):
        scope = account.scope(self.db, self.contract)
        raw = book(scope, stages={"construction": {"capMicros": 20, "maxCalls": 2},
                                  "review": {"capMicros": 20, "retainMicros": 20}},
                   groups=[dict(key="all", steps=[], capMicros=40),
                           dict(key="first", steps=["a"], parent="all", capMicros=20),
                           dict(key="second", steps=["b"], parent="all", capMicros=20)])
        account.configure(self.root, raw, expected_revision=0)
        for _ in range(6):
            self.tick()
        self.assertEqual([n for n, _ in self.prompts()], ["oc", "cx", "oc", "cx"])
        self.assertEqual(account.status(self.root)["heldMicros"], 40)
        with account._connection(self.root) as db:
            self.assertCountEqual([tuple(r) for r in db.execute("SELECT step,stage FROM charges")],
                                  [(step, stage) for step in "ab" for stage in ("construction", "review")])

    def test_blocked_child_does_not_open_client(self):
        scope = account.scope(self.db, self.contract)
        account.configure(self.root, book(scope, groups=[dict(key="root", steps=["a", "b"], capMicros=9)]),
                          expected_revision=0)
        self.assertEqual(self.tick()["dispatchCount"], 0)
        self.assertFalse(self.clients)


class Planning(unittest.TestCase):
    setUp = planner.GoalPlannerTests.setUp
    plan = planner.GoalPlannerTests.plan
    apply = planner.GoalPlannerTests.apply
    factory = planner.GoalPlannerTests.factory

    def test_plan_spends_before_goal_and_preserves_review_and_repair(self):
        scope = account.scope(self.db, self.envelope)
        raw = book(scope, stages={"plan": dict(capMicros=10), "construction": dict(capMicros=40),
                                  "review": dict(capMicros=20, retainMicros=20),
                                  "repair": dict(capMicros=10, retainMicros=10)})
        account.configure(self.root, raw, expected_revision=0)
        goal = self.apply(self.plan()["proposalDigest"])
        result = goal_runner.tick(self.db, self.root, goal["goalId"], limit=1, factory=self.factory)
        self.assertEqual(result["dispatchCount"], 0)
        self.assertEqual(len(self.clients), 1)
        self.assertEqual(account.routing_snapshot(self.root, Allocation(scope, "repair", "a"))[0].available, 10)
        self.assertEqual(account.routing_snapshot(self.root, Allocation(scope, "review", "a"))[0].available, 20)


class Nested(unittest.TestCase):
    setUp = shared.Limits.setUp
    configure = shared.Limits.configure
    race = shared.Limits.race
    reserve = shared.Limits.reserve

    def test_siblings_compete_for_last_parent_allowance(self):
        groups = [dict(key="parent", capMicros=300_000, steps=[])] + [
            dict(key=k, parent="parent", steps=[k], capMicros=300_000) for k in "ab"]
        rules = dict(version=1, requests=[dict(scope=self.a, capMicros=900_000, groups=groups)])
        self.configure(scopeLimits=rules)
        self.assertIsNotNone(self.reserve("no-step", self.a)[1])
        self.race([Allocation(self.a, "construction", k) for k in "ab"])
        self.assertEqual(account.status(self.root)["heldMicros"], 300_000)
        self.assertEqual(self.reserve("review", Allocation(self.a, "review", "b"))[1], "budget_exhausted")
        self.assertIsNotNone(self.reserve("other", Allocation(self.a, "construction", "x"))[1])

    def test_unknown_stage_or_historic_unattributed_charges_stop_new_calls(self):
        self.configure()
        self.assertIsNone(self.reserve("earlier", self.a)[1])
        item = dict(scope=self.a, capMicros=900_000, stages={"construction": dict(capMicros=900_000)})
        self.configure(revision=1, scopeLimits=dict(version=1, requests=[item]))
        self.assertEqual(self.reserve("new", Allocation(self.a, "construction", "a"))[1], "budget_unavailable")
        with self.assertRaises(account.BudgetError):
            self.configure(revision=2)

    def test_reconfiguration_preserves_descendant_and_ancestor_usage(self):
        groups = [dict(key="parent", steps=[], capMicros=300_000),
                  dict(key="first", parent="parent", steps=["a"], capMicros=300_000),
                  dict(key="second", parent="parent", steps=["b"], capMicros=300_000)]
        stages = dict(construction=dict(capMicros=900_000))
        def configure(revision, **rules):
            item = dict(scope=self.a, capMicros=900_000, **rules)
            self.configure(revision=revision, scopeLimits=dict(version=1, requests=[item]))
        configure(0, groups=groups, stages=stages)
        self.assertIsNone(self.reserve("one", Allocation(self.a, "construction", "a"))[1])
        for changed in (dict(stages=stages), dict(groups=groups),
                        dict(stages=stages, groups=[groups[0], groups[1], dict(groups[2], parent=None)]),
                        dict(stages=stages, groups=[groups[0], dict(groups[1], steps=[]),
                                                    dict(groups[2], steps=["a", "b"])])):
            with self.assertRaises(account.BudgetError):
                configure(1, **changed)
            self.assertEqual(account.status(self.root)["revision"], 1)
        configure(1, groups=list(reversed(groups)), stages=stages)
        self.assertEqual(self.reserve("two", Allocation(self.a, "construction", "b"))[1], "budget_exhausted")

    def test_invalid_limits(self):
        for changes in (dict(stages={"invalid": {}}), dict(stages={"review": dict(capMicros=1, retainMicros=2)}),
                        dict(groups=[dict(key="x", parent="x", steps=["a"], capMicros=20)])):
            with self.assertRaises(account.BudgetError):
                self.configure(scopeLimits=book(self.a, **changes)["scopeLimits"])
