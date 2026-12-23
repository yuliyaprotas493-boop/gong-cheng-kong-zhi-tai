"""Real local ledgers, resource files and scheduling. No provider processes."""
import json
import threading
import time
import unittest
from unittest.mock import patch

import autonomy
import autonomy_cli
from autonomy_view import project
import goal_runner as runner
import goal_wakeup as wake
from channel_tasks import ChannelTasks
import resource_config as resources
import spend_account
import test_goal_review as review
import test_goal_runner as goals
import test_model_resources as models
import test_spend_account as accounts


def config(host, roots, **options):
    host.path = host.root / "goals.json"
    rows = [dict(id=t["id"], authorizationDigest=wake.authorization_digest(host.db, t),
                 autoReview=True, repairLimit=0, projectId="project") for t in roots]
    doc = dict(version=1, db=str(host.db), dataDir=str(host.root), goals=rows, **options)
    host.path.write_text(json.dumps(doc))
    tick = runner.tick
    host.enterContext(patch.object(runner, "tick", lambda *a, **kw: tick(*a, factory=host.factory, **kw)))
    return doc


class Sequential(unittest.TestCase):
    factory = review.GoalReviewTests.factory
    prompts = review.GoalReviewTests.prompts

    def setUp(self):
        review.GoalReviewTests.setUp(self)
        self.doc = config(self, [ChannelTasks(self.db).get_task(self.id)])
        self.row = self.doc["goals"][0]

    def test_deadline_drains_one_action_and_resumes_without_duplication(self):
        for value in (0, -1, True, 86401):
            with self.assertRaises(ValueError):
                autonomy.run(self.path, seconds=value)
        with patch.object(autonomy, "monotonic", return_value=10) as clock:
            def expire(source, method):
                if method == "session/prompt":
                    clock.return_value = 11
            self.hook = expire
            report = autonomy.run(self.path, seconds=1)
        self.assertEqual((report["state"], len(self.prompts())), ("deadline", 1))
        self.assertEqual(autonomy.run(self.path)["progress"], 5)
        self.assertEqual(len(self.prompts()), 4)

    def test_stop_after_selection_does_not_defer_unstarted_work(self):
        stop = threading.Event()
        inspect = wake.queue.inspect_candidate
        def interrupt(*args):
            result = inspect(*args)
            stop.set()
            return result
        with patch.object(wake.queue, "inspect_candidate", interrupt):
            report = autonomy.run(self.path, stop=stop)
        self.assertEqual(report["state"], "interrupted")
        self.assertEqual(report["last"][self.id]["state"], "not_started")
        self.assertFalse(self.clients)
        self.assertEqual(autonomy.run(self.path, limit=1)["progress"], 1)
        self.assertEqual(len(self.prompts()), 1)

    def test_pause_interrupt_and_reentry(self):
        ChannelTasks(self.db).pause(self.id)
        self.assertEqual(autonomy.run(self.path)["progress"], 0)
        self.assertEqual(project(self.doc, self.row)["blocker"], "目标已暂停")
        ChannelTasks(self.db).resume(self.id)
        stop = threading.Event()
        self.hook = lambda source, method: stop.set() if method == "session/prompt" else None
        self.assertEqual(autonomy.run(self.path, stop=stop)["state"], "interrupted")
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(autonomy.run(self.path)["progress"], 5)
        self.assertEqual(len(self.prompts()), 4)
        self.assertEqual(runner.status(self.db, self.id)["phase"], "waiting_user_acceptance")

    def test_invalid_schedule_and_unauthorized_goals_never_execute(self):
        copy = dict(self.row, id="other", projectId="another", afterGoal=self.id)
        self.doc["goals"].append(copy)
        self.path.write_text(json.dumps(self.doc))
        with self.assertRaises(ValueError):
            autonomy.run(self.path)
        copy.update(projectId="project")
        self.row["afterGoal"] = "other"
        self.path.write_text(json.dumps(self.doc))
        with self.assertRaises(ValueError):
            autonomy.run(self.path)
        del self.row["afterGoal"]
        self.row["authorizationDigest"] = "0"*64
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(autonomy.run(self.path)["progress"], 0)
        self.assertFalse(self.clients)

    def test_fixed_owner_cannot_be_relabelled_by_schedule(self):
        from intent_entry import digest
        roots = [ChannelTasks(self.db).create_goal(
            "work", dict(self.contract, requestId=name), intent_generation=1,
            intent_owner=digest(["owner", name])) for name in ("alpha", "beta")]
        first, second = [dict(self.row, id=r["id"], authorizationDigest=wake.authorization_digest(self.db, r))
                         for r in roots]
        second["afterGoal"] = first["id"]
        self.doc["goals"] = [first, second]
        self.path.write_text(json.dumps(self.doc))
        autonomy.run(self.path)
        self.assertEqual(len(self.prompts()), 4)
        self.assertFalse(autonomy.released(self.doc, second, readonly=True))
        same = ChannelTasks(self.db).create_goal(
            "work", dict(self.contract, requestId="same"), intent_generation=2,
            intent_owner=digest(["owner", "alpha"]))
        second.update(id=same["id"], authorizationDigest=wake.authorization_digest(self.db, same))
        self.path.write_text(json.dumps(self.doc))
        self.assertTrue(autonomy.released(self.doc, second, readonly=True))
        self.assertEqual(autonomy.run(self.path, limit=1)["progress"], 1)

    def test_advance_cannot_strip_configured_dependency(self):
        root = ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId="later"))
        successor = dict(self.row, id=root["id"], afterGoal=self.id,
                         authorizationDigest=wake.authorization_digest(self.db, root))
        self.doc["goals"].append(successor)
        self.path.write_text(json.dumps(self.doc))
        stripped = dict(successor)
        del stripped["afterGoal"]
        result = wake.advance_goal(self.doc, stripped)
        self.assertEqual(result["actions"][0]["state"], "requires_recheck")
        self.assertFalse(self.clients)

    def test_predecessor_revocation_during_successor_preflight(self):
        root = ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId="later"))
        self.doc["goals"].append(dict(self.row, id=root["id"], afterGoal=self.id,
                                      authorizationDigest=wake.authorization_digest(self.db, root)))
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(autonomy.run(self.path, limit=6)["progress"], 6)
        def revoke(source, method):
            if method == "initialize":
                self.row["authorizationDigest"] = "0"*64
                self.path.write_text(json.dumps(self.doc))
        self.hook = revoke
        autonomy.run(self.path)
        self.assertEqual(self.row["authorizationDigest"], "0"*64)
        self.assertEqual(len(self.prompts()), 4)

    def _stage_pair(self):
        root = ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId="later"))
        successor = dict(self.row, id=root["id"], afterGoal=self.id,
                         authorizationDigest=wake.authorization_digest(self.db, root))
        self.doc["goals"].append(successor)
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(autonomy.run(self.path, limit=6)["progress"], 6)
        self.assertTrue(autonomy.released(self.doc, successor))
        return successor

    def test_restored_predecessor_enrollment_wakes_waiting_successor(self):
        successor = self._stage_pair()
        original = self.path.read_text()
        self.row["authorizationDigest"] = "0" * 64
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(autonomy.run(self.path)["progress"], 0)
        self.path.write_text(original)
        report = autonomy.run(self.path, limit=1)
        self.assertEqual(report["progress"], 1)
        self.assertIn(successor["id"], report["last"])
        self.assertEqual(len(self.prompts()), 5)

    def test_removing_dependency_wakes_waiting_successor(self):
        root = ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId="blocked"))
        self.doc["goals"].append(dict(self.row, id=root["id"], authorizationDigest="0" * 64))
        self.row["afterGoal"] = root["id"]
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(autonomy.run(self.path)["progress"], 0)
        del self.row["afterGoal"]
        self.path.write_text(json.dumps(self.doc))
        self.assertEqual(autonomy.run(self.path, limit=1)["progress"], 1)
        self.assertEqual(len(self.prompts()), 1)

    def test_predecessor_pause_during_proof(self):
        successor = self._stage_pair()
        import mobile_goal
        status = mobile_goal._status
        def pause(*args):
            result = status(*args)
            ChannelTasks(self.db).pause(self.id)
            return result
        with patch.object(mobile_goal, "_status", side_effect=pause):
            self.assertFalse(autonomy.released(self.doc, successor, readonly=True))

    def test_predecessor_pause_after_send_never_adopts_or_repeats(self):
        successor = self._stage_pair()
        def pause(source, method):
            if method == "session/prompt":
                self.hook = None
                ChannelTasks(self.db).pause(self.id)
        self.hook = pause
        autonomy.run(self.path, limit=1)
        step = ChannelTasks(self.db).children_of(successor["id"])[0]
        self.assertEqual(step["textExecution"]["status"], "reconciliation_required")
        ChannelTasks(self.db).resume(self.id)
        with patch.object(wake.queue, "due", return_value=True):
            autonomy.run(self.path)
        self.assertEqual(len(self.prompts()), 5)

    def _invalidate_before_send(self, change):
        successor = self._stage_pair()
        def revoke(source, method):
            if method == "initialize":
                self.hook = None
                change()
        self.hook = revoke
        autonomy.run(self.path, limit=1)
        self.assertFalse(autonomy.released(self.doc, successor))
        self.assertEqual(len(self.prompts()), 4)

    def test_predecessor_paused_after_successor_preflight(self):
        self._invalidate_before_send(lambda: ChannelTasks(self.db).pause(self.id))

    def _first_step_receipt(self):
        # A successor can already have its own receipt at initialize.
        store = ChannelTasks.goal_view(self.db, self.row["id"])
        _, _, steps = runner.load_goal(store, self.row["id"])
        execution = steps[0]["textExecution"]
        path = self.root / "resource-receipts" / (execution["invocation"] + ".json")
        self.assertEqual(runner.gc.digest(json.loads(path.read_bytes())), execution["receiptDigest"])
        return path

    def test_predecessor_receipt_changed_after_successor_preflight(self):
        self._invalidate_before_send(lambda: self._first_step_receipt().write_text("{}"))

    def test_changed_stage_receipt_blocks_successor(self):
        next_root = ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId="later"))
        successor = dict(self.row, id=next_root["id"], afterGoal=self.id,
                         authorizationDigest=wake.authorization_digest(self.db, next_root))
        self.doc["goals"].append(successor)
        self.path.write_text(json.dumps(self.doc))
        self.assertFalse(autonomy.released(self.doc, successor))
        self.assertEqual(autonomy.run(self.path, limit=6)["progress"], 6)
        self.assertTrue(autonomy.released(self.doc, successor))
        self._first_step_receipt().write_text("{}")
        self.assertFalse(autonomy.released(self.doc, successor))
        self.assertEqual(autonomy.run(self.path)["progress"], 0)
        self.assertEqual(len(self.prompts()), 4)

    def test_unknown_send_never_reissued(self):
        self.behaviors["oc"] = {"raise_after_prompt": True}
        autonomy.run(self.path)
        with patch.object(wake.queue, "due", return_value=True):
            autonomy.run(self.path)
        self.assertEqual(len(self.prompts()), 1)
        self.assertIsNone(project(self.doc, self.row)["estimateSec"])

    def test_no_progress_even_if_action_claims_success(self):
        with patch.object(wake, "advance_goal", return_value={"actions":[{"state":"completed"}]}) as advance:
            result = autonomy.run(self.path)
        advance.assert_called_once()
        self.assertEqual((result["progress"], result["cycles"]), (0, 2))

    def test_budget_exhaustion_stops_immediately(self):
        spend_account.configure(self.root, accounts.policy(cap=1), expected_revision=0)
        result = autonomy.run(self.path)
        self.assertEqual(result["last"][self.id]["reason"], "budget_exhausted")
        self.assertIn("预算", project(self.doc, self.row)["blocker"])
        self.assertEqual((result["cycles"], result["progress"]), (2, 0))
        self.assertFalse(self.clients)

    def test_measured_time_and_tampered_receipt(self):
        steps = [*self.contract["steps"], dict(self.contract["steps"][1], key="c", dependsOn=["b"])]
        root = ChannelTasks(self.db).create_goal("work", dict(self.contract, steps=steps, requestId="three"))
        self.row.update(id=root["id"], authorizationDigest=wake.authorization_digest(self.db, root))
        self.path.write_text(json.dumps(self.doc))
        self.hook = lambda source, method: time.sleep(.01) if method == "session/prompt" else None
        self.assertIsNone(project(self.doc, self.row)["estimateSec"])
        autonomy.run(self.path, limit=6)
        view = project(self.doc, self.row)
        self.assertEqual((view["completed"], view["samples"]), (2, 2))
        self.assertGreater(view["estimateSec"], 0)
        receipt = self._first_step_receipt()
        receipt.write_text("{}")
        self.assertIsNone(project(self.doc, self.row)["estimateSec"])


class Concurrent(unittest.TestCase):
    factory = goals.GoalRunnerTests.factory
    prompts = goals.GoalRunnerTests.prompts

    def setUp(self):
        goals.GoalRunnerTests.setUp(self)
        sources = {"version": 1, "sources": [models.policy("oc", "opencode", "pool", "oc/model"),
                                             models.policy("cx", "codex", "pool2", "codex-model")]}
        mr = runner.mr
        rev = resources.change(self.root, mr, resources.snapshot(self.root, mr)[3], sources=sources)
        resources.change(self.root, mr, rev, seat="li_ritual.1", bindings=[models.binding("cx", "codex", "codex-model")])
        roots = [ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId=f"req-{n}",
                 steps=[dict(step, dependsOn=[])])) for n, step in enumerate(self.contract["steps"])]
        doc = config(self, roots, maxConcurrent=2, organization=True)
        for n, row in enumerate(doc["goals"]):
            row.update(autoReview=False, projectId=f"project-{n}")
        self.path.write_text(json.dumps(doc))

    def test_independent_projects_actually_overlap(self):
        barrier = threading.Barrier(2)
        self.hook = lambda method, params: barrier.wait(timeout=5) if method == "session/prompt" else None
        result = autonomy.run(self.path)
        self.assertFalse(barrier.broken)
        self.assertLess(result["cycles"], 8)
        self.assertEqual((len(self.prompts()), result["progress"]), (2, 2))

    def test_budget_competition_and_reentry(self):
        spend_account.configure(self.root, accounts.policy(), expected_revision=0)
        barrier = threading.Barrier(2)
        reserve = spend_account.reserve
        def compete(*args):
            barrier.wait(timeout=5)
            return reserve(*args)
        with patch.object(spend_account, "reserve", side_effect=compete):
            result = autonomy.run(self.path)
        self.assertFalse(barrier.broken)
        self.assertLess(result["cycles"], 8)
        autonomy.run(self.path)
        self.assertEqual(len(self.prompts()), 1)


class DelegatedStage(unittest.TestCase):
    def test_direct_ledger_claim_checks_enrolled_stage(self):
        from channel_tasks import BlockedError
        from intent_entry import digest
        from test_delegated_goal import Mandate
        host = Mandate()
        self.addCleanup(host.doCleanups)
        host.setUp()
        goal = host.commission()["goalId"]
        store = ChannelTasks(host.db)
        first = store.create_goal("work", dict(host.envelope, requestId="before", steps=host.steps),
                                  intent_owner=digest([host.rule["subject"], host.rule["project"]]),
                                  intent_generation=1)
        config = wake.read_config(host.path)
        config["goals"][0]["afterGoal"] = first["id"]
        config["goals"].append(dict(id=first["id"], projectId=host.rule["project"], autoReview=True,
                                    repairLimit=0, authorizationDigest=wake.authorization_digest(host.db, first)))
        host.path.write_text(json.dumps(config))
        task = store.get_task(store.get_task(goal)["goalContract"]["stepIds"]["a"])
        with self.assertRaisesRegex(BlockedError, "predecessor"):
            store.begin_text(task["id"], seat=task["owner"], action="research", effort="max",
                             allow_subscription=False, scope=runner.tt.scope_of(host.root),
                             expected_revision=task["revision"], dispatch_generation="a"*64)
        self.assertNotIn("textExecution", ChannelTasks(host.db).get_task(task["id"]))


class Demo(unittest.TestCase):
    def test_offline_stages_no_new_authority(self):
        report = autonomy_cli.demo()
        self.assertEqual(report["simulatedPrompts"], 8)
        self.assertEqual(report["replay"]["progress"], 0)
        self.assertTrue(report["goals"][-1]["proposal"])
        self.assertTrue(all(g["blocker"] == "等待你验收" for g in report["goals"]))
