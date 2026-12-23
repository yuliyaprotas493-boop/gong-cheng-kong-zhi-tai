"""Real ledger, resource configuration and Rust matcher. Only ACP is simulated."""
import json
import os
import subprocess
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import elastic_schedule as es
import goal_wakeup as wake
import model_resources as mr
import resource_config as cfg
import test_goal_runner as fixture
import test_goal_review as review
from test_model_resources import binding, policy

LIMITS = {"perSeat": 8, "reserveMiB": 1024, "workerMiB": 512}


class Planner(unittest.TestCase):
    def test_linux_memory(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/"self").mkdir()
            (root/"self/cgroup").write_text("0::/nested\n")
            (root/"meminfo").write_text("MemAvailable: 8388608 kB\n")
            (root/"nested").mkdir()
            for folder, high in [(root, 4096), (root/"nested", 8192)]:
                (folder/"memory.max").write_text("max")
                (folder/"memory.high").write_text(str(high << 20))
                (folder/"memory.current").write_text(str(2048 << 20))
            self.assertEqual(es.available_mib(root, root), 2048)
            (root/"nested/memory.current").write_text("invalid")
            self.assertEqual(es.available_mib(root, root), 0)

    def test_bound_and_fail_closed(self):
        rows = [[i//8, [], [[i, 0]]] for i in range(100)]
        for memory, expected in [(1024, 0), (1536, 1), (8192, 14), (20480, 20)]:
            pairs = es.solve(mr.org._console_core_bin(), rows, 20, LIMITS, memory)
            self.assertEqual(len(pairs), expected)
        for invalid in ["[[0,1]]", "[[0,0],[0,0]]", "[[-1,99]]", "[[true,1]]"]:
            with patch("elastic_schedule.subprocess.run") as run:
                run.return_value.stdout = invalid
                with self.assertRaises(ValueError):
                    es.solve("test", rows, 2, LIMITS, 8192)

    def test_remaining_seat_budget_is_enforced_on_both_sides(self):
        rows = [[0, [], [[0, 0]]], [0, [], [[1, 0]]], [1, [], [[1, 0]]]]
        args = (mr.org._console_core_bin(), rows, 2, LIMITS, 8192)
        self.assertEqual(es.solve(*args, capacities=[1, 1]), [[0, 0], [2, 1]])
        with patch("elastic_schedule.subprocess.run") as run:
            run.return_value.stdout = "[[0,0],[1,1]]"
            for caps in ([1, 2], [0, 1], [9, 1], [True, 1], [1]):
                with self.assertRaises(ValueError):
                    es.solve(*args, capacities=caps)

    def test_explicit_wakeup(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"conf.json"
            config = dict(version=1, db=d+"/db", dataDir=d, goals=[], stepParallelism=10,
                          maxConcurrent=2, elastic=LIMITS)
            path.write_text(json.dumps(config))
            with patch("goal_runner.tick") as tick:
                wake.advance_goal(wake.read_config(path), dict(id="goal", autoReview=False, repairLimit=0))
                self.assertEqual(tick.call_args.kwargs["limit"], 10)
                self.assertEqual(tick.call_args.kwargs["elastic"], LIMITS)
            for change in [dict(maxConcurrent=3), dict(elastic=None), dict(elastic={**LIMITS,"perSeat":True})]:
                path.write_text(json.dumps({**config, **change}))
                with self.assertRaises(ValueError):
                    wake.read_config(path)


class Elastic(unittest.TestCase):
    def setUp(self):
        fixture.GoalRunnerTests.setUp(self)
        self.enterContext(patch.object(es, "available_mib", return_value=8192))

    factory = fixture.GoalRunnerTests.factory
    create = fixture.GoalRunnerTests.create
    tick = fixture.GoalRunnerTests.tick
    prompts = fixture.GoalRunnerTests.prompts
    task = fixture.GoalRunnerTests.task

    def setup_pool(self, n, shared=False):
        self.contract["steps"] = [dict(self.contract["steps"][0], key=f"s{i}") for i in range(n)]
        self.create()
        rev = cfg.snapshot(self.root,mr)[3]
        sources = [policy("oc","opencode","pool","oc/model")]
        bindings = list(self.routes)
        for i in range(1,n):
            sources.append(policy(f"alt{i}", "gemini", "pool" if shared else f"pool{i}", f"model{i}"))
            bindings.append(binding(f"alt{i}", "gemini", f"model{i}"))
        rev = cfg.change(self.root,mr,rev,sources={"version":1,"sources":sources})
        rev = cfg.change(self.root,mr,rev,seat="bing.1",bindings=bindings)
        cfg.change(self.root,mr,rev,agent_pool={"maxConcurrent":n,"bindings":bindings})

    def test_status_batch_matches_individual_checks(self):
        self.contract["maxDispatches"] = 100
        self.contract["steps"] = [dict(self.contract["steps"][0], key=f"s{i}") for i in range(100)]
        self.create()
        fixture.ChannelTasks(self.db).add_attention("approval", "check", task_id=self.ids["s1"])
        with patch.dict(os.environ, BATCH_RUST_CHECK="1"), patch.object(
                subprocess, "run", wraps=subprocess.run) as calls:
            view = fixture.gr.status(self.db, self.id)
        self.assertEqual(view["steps"][1]["state"], "approval_or_ancestor")
        self.assertEqual(sum(t["state"] == "ready" for t in view["steps"]), 99)
        self.assertLessEqual(calls.call_count, 4)
        with patch.dict(os.environ, BATCH_RUST_CHECK="0"):
            self.assertEqual(fixture.gr.status(self.db, self.id), view)

    def test_configuration_change_before_claim(self):
        self.setup_pool(1)
        original = es.select

        def change(*args):
            result = original(*args)
            rev = cfg.snapshot(self.root, mr)[3]
            cfg.change(self.root, mr, rev, agent_pool={"maxConcurrent": 0, "bindings": []})
            return result

        with patch.object(es, "select", side_effect=change):
            report = self.tick(elastic=LIMITS)
        self.assertEqual(report["actions"][0]["reason"], "configuration_changed")
        self.assertEqual(report["dispatchCount"], 0)
        self.assertFalse(self.clients)

    def test_shrink_and_stop_at_budget(self):
        self.contract["maxDispatches"] = 2
        self.setup_pool(2)
        first = self.tick(elastic=dict(LIMITS, perSeat=1))
        self.assertEqual(first["dispatchCount"], 1)
        second = self.tick(elastic=LIMITS)
        self.assertEqual(second["dispatchCount"], 2)
        self.assertEqual(self.tick(elastic=LIMITS)["actions"], [])
        self.assertEqual(len(self.prompts()), 2)

    def test_no_pool_never_falls_back_to_formal(self):
        self.create()
        result = self.tick(elastic=LIMITS)
        self.assertEqual(result["dispatchCount"], 0)
        self.assertFalse(result["actions"][0]["claimIssued"])
        self.assertFalse(self.clients)

    def test_shared_quota_and_single_worker(self):
        self.setup_pool(2, shared=True)
        result = self.tick(elastic=LIMITS)
        self.assertEqual(result["dispatchCount"], 1)
        self.assertEqual(len(self.prompts()), 1)
        receipt = next((self.root/"resource-receipts").glob("*.json"))
        self.assertTrue(json.loads(receipt.read_text())["departmentWorker"])

    def test_pressure_and_cooldown_no_claim(self):
        self.setup_pool(1)
        with patch.object(es, "available_mib", return_value=1024):
            self.assertEqual(self.tick(elastic=LIMITS)["actions"][0]["reason"], "memory_pressure")
        (self.root/"resource-pools").mkdir(exist_ok=True)
        (self.root/"resource-pools/pool.json").write_text('{"until":9000000000}')
        result = self.tick(elastic=LIMITS)
        self.assertEqual(result["actions"][0]["reason"], "no_eligible_pool")
        self.assertEqual(result["dispatchCount"], 0)
        self.assertFalse(self.clients)

    def test_cross_goal_leases(self):
        def borrow(owner, pool, policy=LIMITS):
            return es.reserve(self.root, mr, owner, pool, policy)
        with borrow("a", "one", dict(LIMITS, perSeat=1)) as reason:
            self.assertIsNone(reason)
            with borrow("b", "one") as reason:
                self.assertEqual(reason, "pool_reserved")
            with borrow("a", "two") as reason:
                self.assertEqual(reason, "seat_capacity")
            with patch.object(es, "available_mib", return_value=1800), borrow("b", "two") as reason:
                self.assertEqual(reason, "memory_pressure")
        with borrow("a", "one") as reason:
            self.assertIsNone(reason)

    def test_partial_lease_prevents_speculative_workers(self):
        self.setup_pool(3)
        with es.reserve(self.root, mr, "bing.1", "another-pool", dict(LIMITS, perSeat=2)) as reason:
            self.assertIsNone(reason)
            report = self.tick(elastic=LIMITS)
            self.assertEqual(len(report["actions"]), 1)
            self.assertEqual(report["dispatchCount"], 1)
        self.assertEqual(self.tick(elastic=LIMITS)["dispatchCount"], 3)

    def test_expand_and_release(self):
        n = 5
        self.setup_pool(n)
        barrier = threading.Barrier(n, timeout=10)
        self.hook = lambda method, _: barrier.wait() if method=="session/prompt" else None
        with patch.object(es, "available_mib", return_value=8192):
            report = self.tick(elastic=LIMITS, limit=n)
        self.assertEqual(report["dispatchCount"], n, report["actions"])
        self.assertEqual([s["state"] for s in report["steps"]], ["review_required"]*n, report["actions"])
        with mr.agent_capacity(self.root,"next",1) as acquired:
            self.assertTrue(acquired)


class ReviewPressure(unittest.TestCase):
    setUp = review.GoalReviewTests.setUp
    factory = review.GoalReviewTests.factory
    tick = review.GoalReviewTests.tick
    prompts = review.GoalReviewTests.prompts

    def test_review_does_not_bypass_memory_limit(self):
        self.tick()
        with patch.object(es, "available_mib", return_value=0):
            report = fixture.gr.tick(self.db, self.root, self.id, factory=self.factory,
                                     auto_review=True, elastic=LIMITS)
        self.assertEqual(report["actions"][0]["reason"], "memory_pressure")
        self.assertEqual([s for s, _ in self.prompts()], ["oc"])
        with patch.object(es, "available_mib", return_value=4096):
            fixture.gr.tick(self.db, self.root, self.id, factory=self.factory,
                            auto_review=True, elastic=LIMITS)
        self.assertEqual([s for s, _ in self.prompts()], ["oc", "cx"])
