"""Real config, SQLite and Rust assignments, no provider access."""
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import elastic_schedule as es
import goal_runner
import mobile_goal as mobile
import model_resources as mr
import pool_capacity
import spend_account as account
import test_elastic_schedule as scheduling
import test_goal_planner as planning
import test_goal_review as reviewing


def prices(cap, *quotes):
    return dict(capMicros=cap, unit="CNY", routes=[
        dict(sourceId=source, model=model, funding="free", reserveMicros=amount)
        for source, model, amount in quotes])


class ElasticBudget(unittest.TestCase):
    setUp = scheduling.Elastic.setUp
    setup_pool = scheduling.Elastic.setup_pool
    create = scheduling.Elastic.create
    tick = scheduling.Elastic.tick
    prompts = scheduling.Elastic.prompts
    factory = scheduling.Elastic.factory

    def enable(self, cap=900_000, shared=False):
        self.setup_pool(3, shared)
        book = prices(cap, ("oc", "oc/model", 800_000), ("alt1", "model1", 450_000),
                      ("alt2", "model2", 450_000))
        account.configure(self.root, book, expected_revision=0)
        return book

    def test_cheap_pair_beats_one_expensive_dispatch_and_wait_does_not_claim(self):
        self.enable()
        report = self.tick(limit=3, elastic=scheduling.LIMITS)
        self.assertEqual(report["dispatchCount"], 2)
        self.assertCountEqual([c.source["id"] for c in self.clients], ["alt1", "alt2"])
        self.assertEqual(len(self.prompts()), 2)
        self.assertEqual(account.status(self.root)["heldMicros"], 900_000)
        blocked = self.tick(limit=3, elastic=scheduling.LIMITS)
        self.assertEqual(blocked["actions"][0]["reason"], "budget_exhausted")
        self.assertFalse(blocked["actions"][0]["claimIssued"])
        self.assertEqual(blocked["dispatchCount"], 2)
        self.assertEqual(len(self.clients), 2)

    def test_pool_can_use_same_low_quote_twice_only_with_explicit_width(self):
        self.enable(2_000_000, shared=True)
        limits = dict(scheduling.LIMITS, poolSlots={"pool": 2})
        self.assertEqual(self.tick(limit=3, elastic=limits)["dispatchCount"], 2)
        self.assertEqual([c.source["id"] for c in self.clients], ["alt1", "alt1"])
        self.assertEqual(account.status(self.root)["heldMicros"], 900_000)

    def test_disabled_pool_stays_exclusive_and_missing_price_is_not_free(self):
        book = self.enable(shared=True)
        self.assertEqual(self.tick(limit=3, elastic=scheduling.LIMITS)["dispatchCount"], 1)
        book["routes"] = prices(0, ("other", "else", 1))["routes"]
        account.configure(self.root, book, expected_revision=1)
        report = self.tick(limit=3, elastic=scheduling.LIMITS)
        self.assertEqual(report["actions"][0]["reason"], "budget_unpriced")
        self.assertEqual(report["dispatchCount"], 1)
        self.assertEqual(len(self.prompts()), 1)

    def test_python_rechecks_budget_and_width_after_solver(self):
        rows = [[0, [], [[0, 0]]] for _ in range(2)]
        args = ("ignored", rows, 2, scheduling.LIMITS, 8192)
        with patch("elastic_schedule.subprocess.run") as run:
            run.return_value.stdout = "[[0,0],[1,0]]"
            for width, balance, costs in (
                    ([1], 2, [[1], [1]]), ([2], 1, [[1], [1]]), ([True], 2, [[1], [1]]),
                    ([2], True, [[1], [1]]), ([2], 2, [[False], [1]]), ([2], 2, [[1]]),
                    ([], 2, [[1], [1]]), ([2], 2, [[0], [1]])):
                with self.assertRaises(ValueError):
                    es.solve(*args, capacity=(2, 0, 1), pool_slots=width, budget=(balance, costs))

    def test_policy_cannot_implicitly_expand_any_limit(self):
        valid = dict(scheduling.LIMITS, maxWorkers=32, perSeat=32, poolSlots={"pool":32})
        es.validate_wakeup_limits(dict(maxConcurrent=2, stepParallelism=16, elastic=valid))
        for change in (dict(maxWorkers=51), dict(maxWorkers=False), dict(maxWorkers=16),
                       dict(poolSlots={"pool":33}), dict(poolSlots={"pool":0}),
                       dict(poolSlots={"pool":True}), dict(poolSlots={"../pool":2})):
            with self.assertRaises(ValueError):
                es.validate({**valid, **change})
        with self.assertRaises(ValueError):
            es.validate_wakeup_limits(dict(maxConcurrent=2, stepParallelism=17, elastic=valid))


    def test_legacy_exclusive_holder_cannot_consume_any_dispatch(self):
        self.contract["maxDispatches"] = 3
        self.enable(2_000_000, shared=True)
        limits = dict(scheduling.LIMITS, poolSlots={"pool":3})
        path = self.root / "resource-pools/pool.json"
        with pool_capacity.acquire(path):
            # The hint can go stale before preclaim. Both gates must be safe.
            for bypass in (False, True):
                with ExitStack() as stack:
                    if bypass:
                        stack.enter_context(patch.object(pool_capacity, "available", return_value=True))
                    blocked = self.tick(limit=3, elastic=limits)
                    self.assertEqual(blocked["dispatchCount"], 0)
                    self.assertTrue(all(not a["claimIssued"] and a["reason"] == "pool_reserved"
                                        for a in blocked["actions"]))
                    self.assertEqual(self.prompts(), [])
        self.assertEqual(self.tick(limit=3, elastic=limits)["dispatchCount"], 3)
        self.assertEqual(len(self.prompts()), 3)
        with pool_capacity.acquire(path):
            pass

    def test_revoked_after_reservation_withdraws_without_submission(self):
        book = self.enable(900_000, shared=True)
        reserve = account.reserve

        def change(*args, **kwargs):
            result = reserve(*args, **kwargs)
            book["capMicros"] = 0
            account.configure(self.root, book, expected_revision=1)
            return result

        with patch.object(account, "reserve", side_effect=change):
            self.tick(limit=1, elastic=dict(scheduling.LIMITS, poolSlots={"pool":2}))
        self.assertEqual(self.prompts(), [])
        self.assertEqual(account.status(self.root)["heldMicros"], 0)
        path, = (self.root/"resource-receipts").glob("*.json")
        self.assertEqual(json.loads(path.read_text())["waitingReason"], "budget_changed")

    def test_mid_wave_reprice_requires_replanning_without_claim(self):
        book = self.enable(shared=True)
        select = es.select

        def change(*args, **kwargs):
            result = select(*args, **kwargs)
            book["routes"][1]["reserveMicros"] = 820_000
            account.configure(self.root, book, expected_revision=1)
            return result

        with patch.object(es, "select", side_effect=change):
            report = self.tick(limit=2, elastic=dict(scheduling.LIMITS, poolSlots={"pool":2}))
        self.assertEqual(report["dispatchCount"], 0)
        self.assertEqual(self.clients, [])
        self.assertEqual(account.status(self.root)["heldMicros"], 0)


class PoolLimits(unittest.TestCase):
    def test_live_narrow_width_and_legacy_exclusive_are_respected(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "pool.json"
        with pool_capacity.acquire(path, 3):
            with pool_capacity.acquire(path, 2):
                for width in (1, 2, 3, 50):
                    with self.assertRaises(BlockingIOError), pool_capacity.acquire(path, width):
                        self.fail("exceeded narrowest active limit")
            with pool_capacity.acquire(path, 3), pool_capacity.acquire(path, 3):
                with self.assertRaises(BlockingIOError), pool_capacity.acquire(path, 50):
                    self.fail("exceeded active limit")
        with pool_capacity.acquire(path):
            with self.assertRaises(BlockingIOError), pool_capacity.acquire(path, 2):
                self.fail("overlapped exclusive user")
        with ExitStack() as held:
            for _ in range(50):
                held.enter_context(pool_capacity.acquire(path, 50))
            with self.assertRaises(BlockingIOError), pool_capacity.acquire(path, 50):
                self.fail("exceeded global bound")

    def test_cooldown_does_not_move_backwards(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "pool.json"
        for new in (120, 30, 50):
            pool_capacity.extend_cooldown(path, new)
        self.assertEqual(pool_capacity.cooling_until(path), 120)
        path.write_text('{"until":true}')
        self.assertGreater(pool_capacity.cooling_until(path), 1e20)


class OwnerProjection(unittest.TestCase):
    setUp = reviewing.GoalReviewTests.setUp
    tick = reviewing.GoalReviewTests.tick
    factory = reviewing.GoalReviewTests.factory

    def call(self, owner):
        root = mobile.ChannelTasks(self.db).get_task(self.id)
        digest = mobile.wake.authorization_digest(self.db, root)
        file = self.root / "config.json"
        file.write_text(json.dumps(dict(version=1, db=str(self.db), dataDir=str(self.root),
            goals=[dict(id=self.id, authorizationDigest=digest, autoReview=True, repairLimit=0)])))
        return mobile.execute(file, self.id, digest, "status", owner=owner)

    def test_owner_only_pending_and_actual_are_separate_and_local_to_goal(self):
        self.assertNotIn("budget", self.call(True))
        book = prices(3_000_000, ("oc", "oc/model", 800_000), ("cx", "cx-model", 650_000))
        account.configure(self.root, book, expected_revision=0)
        self.assertEqual(self.call(True)["budget"], {"state":"empty"})
        self.tick()
        first, = account.status(self.root, pending=3)["pending"]
        self.tick()
        self.assertEqual(self.call(True)["budget"], dict(state="recorded", unit="CNY",
            pendingCount=2, heldMicros="1450000", settledCount=0, spentMicros=None))
        self.assertNotIn("budget", self.call(False))
        account.settle(self.root, first["invocation"], 0, "c"*64)
        self.assertEqual(self.call(True)["budget"], dict(state="recorded", unit="CNY",
            pendingCount=1, heldMicros="650000", settledCount=1, spentMicros="0"))
        for db, contract in ((self.db, dict(self.contract, requestId="another")),
                             (self.root/"other.json", self.contract)):
            self.assertEqual(account.goal_usage(self.root, db, contract), {"state":"empty"})
        (self.root/account.ACCOUNT/"account.sqlite3").rename(self.root/"missing")
        self.assertEqual(self.call(True)["budget"], {"state":"unavailable"})
        self.assertNotIn("budget", self.call(False))


class PlanProjection(unittest.TestCase):
    setUp = planning.GoalPlannerTests.setUp
    plan = planning.GoalPlannerTests.plan
    apply = planning.GoalPlannerTests.apply
    factory = planning.GoalPlannerTests.factory

    def test_initial_plan_and_construction_share_one_request_scope(self):
        account.configure(self.root, prices(100, ("oc", "oc/model", 3)), expected_revision=0)
        proposal = self.plan()
        goal = self.apply(proposal["proposalDigest"])
        goal_runner.tick(self.db, self.root, goal["goalId"], limit=1, factory=self.factory)
        self.assertEqual(account.goal_usage(self.root, self.db, proposal["contract"]),
                         dict(state="recorded", unit="CNY", pendingCount=2, heldMicros="6",
                              settledCount=0, spentMicros=None))


class CancelledQuota(unittest.TestCase):
    def test_cancelled_429_still_cools_sibling(self):
        import test_model_resources as models
        case = models.ResourceTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.bindings = case.bindings[:1]
        case.behaviors = {"oc":{"prompt_error":{"code":429, "data":{"retryAfterSeconds":90}}}}
        params = dict(worker_id="first", admission=es.Admission("shared", 2, (), 2))
        rec = case.run_job(cancel_check=lambda: bool(case.prompts()), **params)
        self.assertEqual(rec["state"], "needs_review")
        self.assertEqual(rec["cancellation"]["phase"], "response_race")
        case.behaviors = {}
        self.assertEqual(case.run_job(invocation="other", **params)["state"], "resource_waiting")
        self.assertEqual(len(case.prompts()), 1)
        case.now += 91
        self.assertEqual(case.run_job(invocation="other", **params)["state"], "completed")
        self.assertEqual(len(case.prompts()), 2)

    def test_real_reservation_cannot_be_reentered_moved_or_reused(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "pool.json"
        with pool_capacity.preclaim(path, es.Admission("pool", 2, (), 2)) as token:
            with pool_capacity.slot(path, token):
                with self.assertRaises(ValueError), pool_capacity.slot(path, token):
                    self.fail()
            with self.assertRaises(ValueError), pool_capacity.slot(path.with_name("other.json"), token):
                self.fail()
        with self.assertRaises(ValueError), pool_capacity.slot(path, token):
            self.fail()
