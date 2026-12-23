"""Trusted proposal and channel-ledger checks, no external calls."""
from copy import deepcopy
from dataclasses import replace
import time
import subprocess
import threading
import test_elastic_schedule as elastic
import sys
from pathlib import Path
import organization_graph as org
import unittest

from channel_tasks import ChannelTasks
from organization_graph import Group, compile_graph
import test_goal_runner as goals


class GraphTests(unittest.TestCase):
    setUp = goals.GoalRunnerTests.setUp
    create = goals.GoalRunnerTests.create

    factory = goals.GoalRunnerTests.factory
    prompts = goals.GoalRunnerTests.prompts

    def test_elastic_graph_single_parent_slot(self):
        from unittest.mock import patch
        self.enterContext(patch.object(elastic.es, "available_mib", return_value=8192))
        elastic.Elastic.setup_pool(self, 2)
        group = Group("team", ("s0", "s1"), ("research",), self.contract["expiresAt"], 1)
        for count in (1, 2):
            report = org.tick(self.db, self.root, self.id, groups=(group,), factory=self.factory,
                              elastic=elastic.LIMITS)
            self.assertEqual(report["dispatchCount"], count)
            self.assertEqual(len(report["steps"]), 2)
        self.assertEqual(len(self.prompts()), 2)

    def test_independent_workers_overlap(self):
        from unittest.mock import patch
        self.enterContext(patch.object(elastic.es, "available_mib", return_value=8192))
        elastic.Elastic.setup_pool(self, 2)
        barrier = threading.Barrier(2, timeout=5)
        def overlap(method, params):
            if method == "session/prompt":
                barrier.wait()
        self.hook = overlap
        result = org.tick(self.db, self.root, self.id, factory=self.factory, elastic=elastic.LIMITS)
        self.assertEqual(len(result["actions"]), 2)
        self.assertEqual(len(self.prompts()), 2)

    def test_tick_respects_same_resource_in_all_lanes(self):
        self.contract["steps"][1]["dependsOn"] = []
        root, a, b = self.groups()
        groups = root, a, replace(b, writes=a.writes)
        self.create()
        def run():
            return org.tick(self.db, self.root, self.id, groups=groups, factory=self.factory, parallelism=2)
        self.assertEqual([a["taskId"] for a in run()["actions"]], [self.ids["a"]])
        self.assertEqual([a["taskId"] for a in run()["actions"]], [self.ids["b"]])
        self.assertEqual(len(self.prompts()), 2)

    def test_foreign_process_blocks_write_then_releases(self):
        self.create()
        cmd = """from contextlib import ExitStack
from pathlib import Path
import sys
from types import SimpleNamespace
from organization_leases import _acquire
with ExitStack() as stack:
    group = SimpleNamespace(reads=("report.md",), writes=())
    assert _acquire(stack, Path(sys.argv[1]) / "organization-leases", group)
    print("held", flush=True)
    input()
"""
        def run():
            return org.tick(self.db, self.root, self.id, groups=self.groups(), factory=self.factory)
        with subprocess.Popen([sys.executable, "-c", cmd, str(self.root)], cwd=Path(__file__).parent,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as holder:
            try:
                self.assertEqual(holder.stdout.readline().strip(), "held")
                self.assertEqual(run()["actions"], [])
                self.assertEqual(self.prompts(), [])
            finally:
                holder.communicate("\n", timeout=5)
        self.assertEqual(holder.returncode, 0)
        self.assertEqual(run()["actions"][0]["taskId"], self.ids["a"])
        self.assertEqual(len(self.prompts()), 1)

    def compile(self, groups=None, **kwargs):
        return compile_graph(self.contract, groups, now=time.time(), **kwargs)

    def groups(self, width=2):
        expiry = self.contract["expiresAt"]
        root = Group("root", (), ("research", "document"), expiry, width,
                     reads=("report.md",), writes=("report.md",))
        a = Group("first", ("a",), ("research",), expiry, 1, "root", writes=("report.md",))
        b = Group("second", ("b",), ("document",), expiry, 1, "root")
        return root, a, b

    def test_exact_contract_real_ledger_dependency(self):
        graph = self.compile()
        self.assertEqual(graph.contract, self.contract)
        self.create()
        self.assertEqual(graph.select(ChannelTasks(self.db), self.id, now=time.time()), ("a",))
        self.assertEqual(graph.ready({"a": "review_required", "b": "ready"}, now=time.time()), ())
        self.assertEqual(graph.ready({"a": "accepted", "b": "ready"}, now=time.time()), ("b",))
        self.contract["steps"][1]["dependsOn"] = []
        with self.assertRaises(ValueError):
            self.compile().select(ChannelTasks(self.db), self.id, now=time.time())

    def test_one_step_and_deadline(self):
        self.contract["steps"].pop()
        graph = self.compile()
        self.assertEqual(graph.ready({"a": "ready"}, now=time.time()), ("a",))
        self.assertFalse(graph.ready({"a": "ready"}, now=self.contract["expiresAt"]))

    def test_wave_ancestor_active_and_file_conflicts(self):
        self.contract["steps"][1]["dependsOn"] = []
        root, a, b = self.groups()
        states = dict(a="ready", b="ready")
        self.assertEqual(self.compile([root, a, b]).ready(states, now=time.time()), ("a", "b"))
        for groups in (self.groups(1), (root, a, replace(b, reads=a.writes)),
                       (root, a, replace(b, writes=a.writes))):
            graph = self.compile(groups)
            self.assertEqual(graph.ready(states, now=time.time()), ("a",))
            self.assertEqual(graph.ready(states, now=time.time(), active={"b"}), ())
            states["a"] = "accepted"
            self.assertEqual(graph.ready(states, now=time.time()), ("b",))
            states["a"] = "ready"

    def test_invalid_overlay(self):
        root, a, b = self.groups()
        for changed in (dict(parent="first"), dict(parent="unknown"), dict(steps=("b",)),
                        dict(writes=("other",)), dict(writes=("a/../report.md",)),
                        dict(capabilities=("document",)), dict(width=3), dict(deadline=0)):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.compile([root, replace(a, **changed), b])

    def test_frozen_and_invalid_proposals(self):
        graph = self.compile()
        old = deepcopy(self.contract)
        self.contract["steps"][0]["instruction"] = "changed"
        with self.assertRaises(ValueError):
            self.compile(previous=graph, locked=("a",))
        self.assertEqual(graph.contract, old)
        for changed in (dict(dependsOn=["b"]), dict(action="execute")):
            self.contract = deepcopy(old)
            self.contract["steps"][0].update(changed)
            with self.assertRaises(ValueError):
                self.compile()
        self.contract = old
        self.contract["maxDispatches"] = 1
        with self.assertRaises(ValueError):
            self.compile()


class ReviewBoundary(unittest.TestCase):
    def test_expired_group_blocks_serial_and_elastic_review(self):
        from unittest.mock import patch
        import test_goal_review
        import goal_runner
        case = test_goal_review.GoalReviewTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        now = time.time()
        group = Group("root", ("a", "b"), ("research",), now+5, 1)
        graph = compile_graph(case.contract, [group], now=now)
        def advance(policy=None):
            return goal_runner.tick(case.db, case.root, case.id, graph=graph, factory=case.factory,
                                    auto_review=True, limit=2, elastic=policy)
        advance()
        with patch("time.time", return_value=now+10):
            for policy in (None, elastic.LIMITS):
                self.assertEqual(advance(policy)["actions"], [])
        self.assertEqual([name for name, _ in case.prompts()], ["oc"])
        self.assertEqual(advance()["actions"][0]["action"], "auto_review")
        self.assertEqual([name for name, _ in case.prompts()], ["oc", "cx"])


if __name__ == "__main__":
    unittest.main()
