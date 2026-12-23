"""A withheld quote must not consume a lane, review or organization lease."""
import json
import time
import unittest
from unittest.mock import patch

from channel_tasks import ChannelTasks
import goal_runner as runner
import goal_wakeup as wake
import test_fixed_signoff as signoff
import test_goal_review as reviews
import test_elastic_schedule as elastic
from test_result_scope import BING_CONTEXT_MARKER, FILE, echo
from test_model_resources import binding


class Queue(unittest.TestCase):
    enroll = signoff.SignedViews.enroll

    def setUp(self):
        case = self.case = reviews.GoalReviewTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.contract["steps"][1]["dependsOn"] = []
        contract = dict(case.contract, requestId="quoted", contextFiles={FILE: BING_CONTEXT_MARKER})
        row = ChannelTasks(case.db).create_goal("work", contract)
        case.id, case.ids = row["id"], row["goalContract"]["stepIds"]
        self.enroll(case, case.id)
        with echo(FILE):
            case.tick()
        self.blocked = case.task()

    def check_cycles(self, **options):
        case = self.case
        self.path.write_text(json.dumps(dict(wake.read_config(self.path), **options)))
        tick = runner.tick
        now = time.time()

        def local(*args, **kwargs):
            return tick(*args, **kwargs, factory=case.factory)

        with patch.object(runner, "tick", side_effect=local):
            for i in range(3):
                self.assertEqual(wake.cycle(self.path, clock=lambda: now + i * 61)["state"], "action_processed")
            self.assertEqual(wake.cycle(self.path, clock=lambda: now + 183)["state"], "idle")
        detail = signoff.SignedViews.detail(self)
        self.assertIn("核对资料范围", detail["brain"]["waiting"])
        self.assertEqual([item["state"] for item in detail["steps"]], ["requires_recheck", "accepted"])
        self.assertIn("requires_recheck", str(detail["status"]["departments"]))
        self.assertNotIn(BING_CONTEXT_MARKER, str(detail))
        self.assertEqual(case.task(), self.blocked)
        self.assertEqual(case.task("b")["state"], "completed")
        view = runner.status(case.db, case.id, data_dir=case.root)
        self.assertEqual([s["state"] for s in view["steps"]], ["requires_recheck", "accepted"])
        self.assertEqual(view["phase"], "blocked")
        self.assertEqual(runner.status(case.db, case.id), view)
        self.assertEqual(view["dispatchCount"], 2)
        self.assertEqual(len(case.clients), 3)
        prompts = case.prompts()
        self.assertEqual([s for s, _ in prompts], ["oc", "oc", "cx"])
        self.assertNotIn(BING_CONTEXT_MARKER, str(prompts[-1]))
        self.assertEqual(prompts[-1][1]["originalTask"]["instruction"], "B")

    def test_single_lane(self):
        self.check_cycles()

    def test_elastic_organization(self):
        case = self.case
        rev = elastic.cfg.snapshot(case.root, elastic.mr)[3]
        bindings = [binding("oc", "opencode", "oc/model"), binding("cx", "codex", "cx-model")]
        elastic.cfg.change(case.root, elastic.mr, rev, agent_pool={"maxConcurrent": 2, "bindings": bindings})
        with patch.object(elastic.es, "available_mib", return_value=8192):
            self.check_cycles(organization=True, elastic=elastic.LIMITS)


class Construction(unittest.TestCase):
    def test_quoted_dependency_does_not_block_independent_construction(self):
        import test_goal_runner
        case = test_goal_runner.GoalRunnerTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.contract["contextFiles"] = {FILE: BING_CONTEXT_MARKER}
        case.contract["steps"].append(dict(case.contract["steps"][0], key="c", instruction="C"))
        case.create()
        with echo(FILE):
            case.tick(limit=1)
        case.approve("a")
        case.tick(limit=1)
        report = case.tick(limit=1)
        self.assertEqual(report["steps"][1]["state"], "requires_recheck")
        self.assertEqual(report["actions"][0]["taskId"], case.ids["c"])
        self.assertFalse(case.task("b").get("textExecution"))
        self.assertEqual([p["instruction"] for p in case.prompts()], ["研究 A", "C"])
