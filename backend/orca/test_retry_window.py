"""Lose a temporary receipt between the caller's precheck and the adapter lock."""
import json
import unittest
from unittest.mock import patch

import model_resources
import test_goal_planner
import test_goal_replan
import test_goal_review
import test_task_text


class RetryWindow(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def race(self, case, retry):
        case.behaviors = {}
        case.behavior = {}
        for path in (case.root / "resource-pools").glob("*.json"):
            path.unlink()
        before = case.prompts()
        original = model_resources.run_bound

        def lose_receipt(root, index, bindings, invocation, *args, **kw):
            path = case.root / "resource-receipts" / (invocation + ".json")
            self.assertEqual(json.loads(path.read_bytes())["state"], "resource_waiting")
            path.rename(path.with_suffix(".moved"))
            return original(root, index, bindings, invocation, *args, **kw)

        with patch.object(model_resources, "run_bound", side_effect=lose_receipt) as adapter:
            result = retry()
        adapter.assert_called_once()
        self.assertEqual(case.prompts(), before)
        return result

    def test_planning_and_replanning(self):
        for cls in (test_goal_planner.GoalPlannerTests, test_goal_replan.ReplanTests):
            with self.subTest(cls=cls):
                case = self.fixture(cls)
                if hasattr(case, "replan"):
                    case.output = json.dumps({"steps": case.replacement()})
                    retry = case.replan
                else:
                    retry = case.plan
                case.behavior = {"preflight": {"code": 429}}
                self.assertEqual(retry()["state"], "resource_waiting")
                result = self.race(case, retry)
                self.assertEqual(result["state"], "reconciliation_required")
                self.assertEqual(result["reason"], "missing_planning_receipt")

    def test_execution(self):
        case = self.fixture(test_task_text.TaskTextTests)
        case.behaviors = {k: {"preflight": {"code": 429}} for k in ("oc", "cx")}
        self.assertEqual(case.run_task()["textExecution"]["status"], "resource_waiting")
        result = self.race(case, case.run_task)
        self.assertEqual(result["textExecution"]["status"], "reconciliation_required")

    def test_independent_review(self):
        case = self.fixture(test_goal_review.GoalReviewTests)
        case.tick()
        case.behaviors = {k: {"preflight": {"code": 429}} for k in ("cx", "gem")}
        case.tick()
        marker = case.task()["textExecution"]["autoReview"]
        self.assertEqual(marker["status"], "resource_waiting")
        with patch("time.time", return_value=marker["retryAfter"] + 1):
            self.race(case, case.tick)
        self.assertEqual(case.task()["textExecution"]["autoReview"]["status"], "reconciliation_required")
