import json
import os
import threading
import unittest
from unittest.mock import patch
import test_goal_runner as fixture
import model_resources as mr
import resource_config as cfg
from test_model_resources import binding, policy


class DepartmentWorkers(unittest.TestCase):
    setUp = fixture.GoalRunnerTests.setUp
    factory = fixture.GoalRunnerTests.factory
    task = fixture.GoalRunnerTests.task

    def test_same_department_parallel_workers(self):
        self.contract["steps"][1].update(seat="bing.1", action="research", dependsOn=[])
        fixture.GoalRunnerTests.create(self)
        rev = cfg.snapshot(self.root,mr)[3]
        sources = [policy("oc","opencode","pool","oc/model"), policy("alt","gemini","pool2","other")]
        rev = cfg.change(self.root,mr,rev,sources={"version":1,"sources":sources})
        bindings = self.routes + [binding("alt","gemini","other")]
        rev = cfg.change(self.root,mr,rev,seat="bing.1",bindings=bindings)
        cfg.change(self.root,mr,rev,agent_pool={"maxConcurrent":2,"bindings":bindings})
        barrier = threading.Barrier(2, timeout=4)
        self.hook = lambda method, _: barrier.wait() if method=="session/prompt" else None
        with patch.dict(os.environ,CONSOLE_DEPARTMENT_WORKERS="1"):
            report = fixture.GoalRunnerTests.tick(self, parallelism=2)
        self.assertEqual(report["dispatchCount"],2)
        receipts = [json.loads(p.read_text()) for p in (self.root/"resource-receipts").glob("*.json")]
        self.assertEqual({r["state"] for r in receipts},{"completed"})
        self.assertEqual({r["department"] for r in receipts},{"兵部"})
        self.assertEqual(len({r["departmentWorker"] for r in receipts}),2)
        with mr.agent_capacity(self.root,"next",1) as acquired:
            self.assertTrue(acquired)
