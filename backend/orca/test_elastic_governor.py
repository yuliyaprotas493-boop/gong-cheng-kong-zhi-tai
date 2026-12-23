"""Offline integration. Only synthetic configuration, ledgers and model clients."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import elastic_schedule as es
import goal_wakeup as wake
import model_resources as mr
import test_elastic_schedule as base
import test_goal_wakeup as wake_base

LIMITS = base.LIMITS


class Host(unittest.TestCase):
    def test_nested_pressure_stop_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "self").mkdir()
            (root / "self/cgroup").write_text("0::/nested")
            (root / "meminfo").write_text("MemAvailable: 8388608 kB")
            (root / "pressure").mkdir()
            group = root / "nested"
            group.mkdir()
            (group / "memory.high").write_text("max")
            (group / "memory.max").write_text(str(4096 << 20))
            (group / "memory.current").write_text(str(1024 << 20))
            for psi in [root / "pressure/memory", root / "memory.pressure", group / "memory.pressure"]:
                for pressure, expected in [("0.20", 3072), ("1.00", 0), ("NaN", 0), ("0.00", 3072)]:
                    psi.write_text(f"full avg10={pressure} avg60=0.10 avg300=0.02 total=100")
                    self.assertEqual(es.available_mib(root, root), expected)
            (group / "memory.current").write_text("-1")
            self.assertEqual(es.available_mib(root, root), 0)

    def test_killed_process_drops_lease_and_agent_slot(self):
        code = """
import sys, os
import model_resources as mr
import elastic_schedule as es
es.available_mib = lambda: 8192
root = sys.argv[1]
with es.reserve(root, mr, "a", "p", dict(perSeat=2,reserveMiB=1024,workerMiB=512)) as reason:
    with mr.agent_capacity(root, "synthetic", 1) as acquired:
        assert reason is None and acquired
        print("held", flush=True)
        sys.stdin.read(1)
        os._exit(91)
"""
        with tempfile.TemporaryDirectory() as d, patch.object(es, "available_mib", return_value=8192):
            route = es.Admission("other", 1, es.resource_stamp(d))
            with subprocess.Popen([sys.executable, "-c", code, d], cwd=Path(__file__).parent,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
                try:
                    self.assertEqual(process.stdout.readline().strip(), "held")
                    with es.reserve(d, mr, "b", route, LIMITS) as reason:
                        self.assertEqual(reason, "agent_capacity")
                finally:
                    process.communicate("x", timeout=5)
                self.assertEqual(process.returncode, 91)
            with es.reserve(d, mr, "b", route, LIMITS) as reason:
                self.assertIsNone(reason)
                with mr.agent_capacity(d, "next", 1) as acquired:
                    self.assertTrue(acquired)

    def test_new_core_result_cannot_exceed_share(self):
        rows = [[0, [], [[i, 0]]] for i in range(4)]
        with patch("elastic_schedule.subprocess.run") as run:
            run.return_value.stdout = "[[0,0],[1,1]]"
            with self.assertRaisesRegex(ValueError, "invalid elastic plan size"):
                es.solve("test", rows, 4, LIMITS, 8192, capacity=(4, 2, 2))


class Pipeline(unittest.TestCase):
    setUp = base.Elastic.setUp
    setup_pool = base.Elastic.setup_pool
    factory = base.Elastic.factory
    create = base.Elastic.create
    tick = base.Elastic.tick
    prompts = base.Elastic.prompts
    task = base.Elastic.task

    def test_memory_collapses_after_planning_and_recovers(self):
        self.setup_pool(2)
        with patch.object(es, "available_mib", side_effect=[8192, 1024, 1024]):
            result = self.tick(elastic=LIMITS)
        self.assertEqual(result["dispatchCount"], 0)
        self.assertEqual([a["reason"] for a in result["actions"]], ["memory_pressure"] * 2)
        self.assertFalse(self.clients)
        self.assertEqual(self.tick(elastic=LIMITS)["dispatchCount"], 2)

    def test_quota_changed_during_planning(self):
        self.setup_pool(1)
        select = es.select

        def race(*args):
            result = select(*args)
            (self.root / "quota-live.json").write_text("{}")
            return result

        with patch.object(es, "select", side_effect=race):
            result = self.tick(elastic=LIMITS)
        self.assertEqual(result["actions"][0]["reason"], "configuration_changed")
        self.assertFalse(self.clients)

    def test_two_goals_share_pools_while_large_wave_is_held(self):
        self.setup_pool(4)
        large = self.id
        self.contract.update(requestId="second", steps=self.contract["steps"][:1])
        self.create()
        small = self.id
        held = threading.Barrier(3, timeout=8)
        release = threading.Event()
        lock = threading.Lock()
        arrivals = []

        def pause(method, params):
            if method == "session/prompt":
                with lock:
                    arrivals.append(1)
                    first_wave = len(arrivals) <= 2
                if first_wave:
                    held.wait()
                    if not release.wait(8):
                        raise TimeoutError

        def launch(goal):
            return base.fixture.gr.tick(self.db, self.root, goal, factory=self.factory,
                                        elastic=LIMITS, limit=4, contenders=2)

        self.hook = pause
        with ThreadPoolExecutor(2) as executor:
            slow = executor.submit(launch, large)
            try:
                held.wait()
                self.assertEqual(launch(small)["dispatchCount"], 1)
                self.assertFalse(slow.done())
            finally:
                release.set()
            self.assertEqual(slow.result(timeout=8)["dispatchCount"], 2)
        self.assertEqual(len(self.prompts()), 3)

    def test_fixed_workers_and_goal_competitors(self):
        self.setup_pool(4)
        with mr.agent_capacity(self.root, "legacy", 4) as acquired:
            self.assertTrue(acquired)
            report = self.tick(elastic=LIMITS, limit=4, contenders=2)
            self.assertEqual(report["dispatchCount"], 1)
        self.assertEqual(self.tick(elastic=LIMITS, limit=4)["dispatchCount"], 4)


def miss(reason):
    return {"actions": [dict(state="resource_waiting", claimIssued=False, reason=reason)]}


class Queue(unittest.TestCase):
    setUp = wake_base.WakeupTests.setUp
    write = wake_base.WakeupTests.write
    cycle = wake_base.WakeupTests.cycle
    advance = wake_base.WakeupTests.advance

    def test_resource_waiter_first_after_release(self):
        self.config.update(maxConcurrent=2, stepParallelism=4, elastic=LIMITS)
        self.write()
        started, release = threading.Event(), threading.Event()

        def hold(*args):
            started.set()
            if not release.wait(4):
                raise TimeoutError
            return self.advance(*args)

        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(self.cycle, advance=hold)
            try:
                self.assertTrue(started.wait(3))
                result = self.cycle(advance=lambda *_: miss("agent_capacity"))
                self.assertEqual(result["goalId"], "b")
                self.assertEqual(result["retryAt"], self.now + 1)
                self.assertEqual(self.cycle()["state"], "idle")
            finally:
                release.set()
            self.assertEqual(slow.result(timeout=3)["state"], "action_processed")
        self.assertEqual(self.cycle()["goalId"], "b")
        self.assertEqual(self.calls, ["a", "b"])

    def test_empty_pool_does_not_starve_others_or_spin_on_ledger(self):
        self.config["goals"].append(dict(self.config["goals"][0], id="c"))
        self.write()

        def dispatch(config, row):
            return miss("no_eligible_pool") if row["id"] == "a" else self.advance(config, row)

        self.assertEqual(self.cycle(advance=dispatch)["retryAt"], self.now + 5)
        for i in range(8):
            Path(self.config["db"]).write_text(str(i))
            self.assertEqual(self.cycle(advance=dispatch)["goalId"], "bc"[i % 2])
        for _ in range(30):
            self.now += 100
            self.cycle(advance=dispatch)
        self.assertEqual(self.calls, list("bc" * 14))

    def test_wakeup_passes_contention_to_real_tick_boundary(self):
        self.config.update(maxConcurrent=2, stepParallelism=4, elastic=LIMITS)
        self.write()
        with patch("goal_runner.tick", return_value=miss("private error")) as tick:
            result = wake.cycle(self.path, inspect=lambda *_: "ready", clock=lambda: self.now)
            self.assertEqual(tick.call_args.kwargs["contenders"], 2)
            self.assertEqual(result["reason"], "resource_unavailable")
            self.assertNotIn("private error", Path(str(self.path) + ".state.json").read_text())
