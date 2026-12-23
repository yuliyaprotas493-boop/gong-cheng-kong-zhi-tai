"""End-to-end organization tests with local fake clients and temporary ledgers."""
from dataclasses import replace
import json
import time
import unittest
from unittest.mock import patch

import goal_wakeup as wake
import goal_runner as runner
import organization_graph as graph
import spend_account as account
import test_goal_review as review
import test_elastic_schedule as elastic
from channel_tasks import ChannelTasks
from test_spend_stages import book


class Wake:
    def enroll(self, root, **options):
        self.path = self.root / "host.json"
        row = dict(id=root["id"], authorizationDigest=wake.authorization_digest(self.db, root),
                   autoReview=True, repairLimit=0, acceptedCostMicros=10, projectId="first")
        self.config = dict(version=1, db=str(self.db), dataDir=str(self.root),
                           organization=True, goals=[row], **options)
        original = runner.tick
        self.enterContext(patch.object(runner, "tick", side_effect=lambda *a, **kw:
                                      original(*a, **kw, factory=self.factory)))
        return row

    def cycle(self):
        self.path.write_text(json.dumps(self.config))
        return wake.cycle(self.path)


class Budget(Wake, unittest.TestCase):
    setUp = elastic.Elastic.setUp
    create = elastic.Elastic.create
    factory = elastic.Elastic.factory
    prompts = elastic.Elastic.prompts
    task = elastic.Elastic.task

    def prepare(self, **options):
        elastic.Elastic.setup_pool(self, 2)
        root = ChannelTasks(self.db).get_task(self.id)
        row = self.enroll(root, **options)
        scope = account.scope(self.db, self.contract)
        raw = book(scope, groups=[dict(key="first", steps=["s0"], capMicros=0),
                                  dict(key="second", steps=["s1"], capMicros=40)])
        account.configure(self.root, raw, expected_revision=0)
        return row

    def check_second(self, **options):
        self.prepare(**options)
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task("s0")["state"], "queued")
        self.assertEqual(self.task("s1")["textExecution"]["status"], "review_required")
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(account.status(self.root)["heldMicros"], 10)

    def test_elastic_skip_unsupported_effort(self):
        elastic.Elastic.setup_pool(self, 2)
        steps = self.contract["steps"]
        candidate = dict(self.contract, requestId="different-efforts",
                         steps=[dict(steps[0], effort="unsupported"), steps[1]])
        root = ChannelTasks(self.db).create_goal("work", candidate)
        self.ids = root["goalContract"]["stepIds"]
        self.enroll(root, elastic=elastic.LIMITS)
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task("s0")["state"], "queued")
        self.assertEqual(self.task("s1")["textExecution"]["status"], "review_required")
        self.assertEqual(len(self.prompts()), 1)

    def test_elastic_skip_unaffordable(self):
        self.check_second(elastic=elastic.LIMITS)

    def test_unfunded_review_does_not_delay_eligible_construction(self):
        elastic.Elastic.setup_pool(self, 2)
        revision = elastic.cfg.snapshot(self.root, elastic.mr)[3]
        elastic.cfg.change(self.root, elastic.mr, revision, seat="menxia.1",
                           bindings=[elastic.binding("alt1", "gemini", "model1")])
        self.enroll(ChannelTasks(self.db).get_task(self.id), elastic=elastic.LIMITS)
        raw = book(account.scope(self.db, self.contract), groups=[
            dict(key="first", steps=["s0"], capMicros=10),
            dict(key="second", steps=["s1"], capMicros=40)])
        raw["routes"][1].update(sourceId="alt1", model="model1")
        account.configure(self.root, raw, expected_revision=0)
        for _ in range(2):
            self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(len(self.prompts()), 2)
        self.assertEqual(account.status(self.root)["heldMicros"], 20)
        self.assertEqual(self.task("s1")["textExecution"]["status"], "review_required")
        self.assertNotIn("autoReview", self.task("s0")["textExecution"])

    def test_fixed_skip_unaffordable(self):
        self.check_second()


class Review(Wake, unittest.TestCase):
    setUp = review.GoalReviewTests.setUp
    task = review.GoalReviewTests.task
    factory = review.GoalReviewTests.factory
    prompts = review.GoalReviewTests.prompts

    def test_cost_change_during_review_and_before_finalize(self):
        row = self.enroll(ChannelTasks(self.db).get_task(self.id))
        self.assertEqual(self.cycle()["state"], "action_processed")
        def change(source, method):
            if method == "session/prompt":
                row["acceptedCostMicros"] += 1
                self.path.write_text(json.dumps(self.config))
        self.hook = change
        self.assertEqual(self.cycle()["state"], "action_processed")
        row["acceptedCostMicros"] += 1
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task()["state"], "completed")
        self.assertEqual([name for name, _ in self.prompts()], ["oc", "cx"])

    def test_cost_change_before_finalize(self):
        row = self.enroll(ChannelTasks(self.db).get_task(self.id))
        for _ in range(2):
            self.assertEqual(self.cycle()["state"], "action_processed")
        row["acceptedCostMicros"] += 1
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task()["state"], "completed")

    def expired(self, ticks):
        now = time.time()
        group = graph.Group("root", ("a","b"), ("research",), now+10, 1)
        def run(current):
            return graph.tick(self.db, self.root, self.id, groups=[current], factory=self.factory,
                              auto_review=True, limit=1)
        for _ in range(ticks):
            self.assertEqual(len(run(group)["actions"]), 1)
        state = self.task()
        with patch("time.time", return_value=now+20):
            run(replace(group, deadline=now+90))
        self.assertEqual(self.task(), state)
        self.assertEqual(len(self.prompts()), ticks)

    def test_no_extension_at_review(self):
        self.expired(1)

    def test_no_extension_at_finalization(self):
        self.expired(2)

    def add_goal(self, name):
        root = ChannelTasks(self.db).create_goal("work", dict(self.contract, requestId=name))
        return dict(self.config["goals"][0], id=root["id"],
                    authorizationDigest=wake.authorization_digest(self.db, root))

    def test_project_turn_survives_replacing_last_served_goal(self):
        a = self.enroll(ChannelTasks(self.db).get_task(self.id))
        b = dict(self.add_goal("other"), projectId="other", acceptedCostMicros=20)
        self.config["goals"].append(b)
        for row in (a, b, a):
            self.assertEqual(self.cycle(), dict(state="action_processed", goalId=row["id"]))
        self.config["goals"][0] = self.add_goal("replacement")
        self.assertEqual(self.cycle(), dict(state="action_processed", goalId=b["id"]))
        self.assertEqual([name for name, _ in self.prompts()], ["oc", "oc", "cx", "cx"])

    def test_group_deadline_applies_to_manual_tick_after_automatic_dispatch(self):
        row = self.enroll(ChannelTasks(self.db).get_task(self.id))
        now = time.time()
        row["organizationGroups"] = [dict(key="group", steps=["a","b"], capabilities=["research"],
                                          deadline=now+10, width=1, writes=["report.md"])]
        self.assertEqual(self.cycle()["state"], "action_processed")
        with patch("time.time", return_value=now+20):
            runner.tick(self.db, self.root, self.id, auto_review=True)
            row["organizationGroups"][0]["deadline"] = now+120
            self.cycle()
        self.assertEqual(self.task()["textExecution"]["status"], "review_required")
        self.assertEqual(len(self.prompts()), 1)

    def test_host_groups_share_file_locks_and_refill_a_blocked_slot(self):
        from contextlib import ExitStack
        import organization_leases
        contract = {**self.contract, "requestId":"independent",
                    "steps":[dict(step, dependsOn=[]) for step in self.contract["steps"]]}
        root = ChannelTasks(self.db).create_goal("work", contract)
        self.id, self.ids = root["id"], root["goalContract"]["stepIds"]
        row = self.enroll(root)
        common = dict(deadline=self.contract["expiresAt"], width=1, capabilities=["research"])
        row["organizationGroups"] = [
            dict(common, key="root", steps=[], writes=["report.md"], reads=["shared.md"]),
            dict(common, key="one", parent="root", steps=["a"], writes=["report.md"]),
            dict(common, key="two", parent="root", steps=["b"], reads=["shared.md"])]
        held = graph.Group("reader", (), (), time.time()+10, 1, reads=("report.md", "shared.md"))
        with ExitStack() as stack:
            self.assertTrue(organization_leases._acquire(stack, self.root / "organization-leases", held))
            self.assertEqual(self.cycle()["state"], "action_processed")
            self.assertEqual(self.task("a")["state"], "queued")
            self.assertEqual(self.task("b")["textExecution"]["status"], "review_required")
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task("a")["textExecution"]["status"], "review_required")
        self.assertEqual(len(self.prompts()), 2)

    def test_concurrent_projects_conflicting_resource_released_after_prompt(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        row = self.enroll(ChannelTasks(self.db).get_task(self.id), maxConcurrent=2)
        deadline = self.contract["expiresAt"]
        policy = dict(key="group", steps=["a", "b"], capabilities=["research"], deadline=deadline, width=1)
        row["organizationGroups"] = [dict(policy, writes=["same.md"])]
        peer = dict(self.add_goal("other"), projectId="other", acceptedCostMicros=20,
                    organizationGroups=[dict(policy, reads=["same.md"])])
        self.config["goals"].append(peer)
        self.path.write_text(json.dumps(self.config))
        arrived, release = threading.Event(), threading.Event()
        def hold(source, method):
            if method == "session/prompt":
                arrived.set()
                self.assertTrue(release.wait(5))
        self.hook = hold
        stamp = time.time()
        with ThreadPoolExecutor(max_workers=1) as pool:
            active = pool.submit(wake.cycle, self.path)
            try:
                self.assertTrue(arrived.wait(5))
                result = wake.cycle(self.path)
                self.assertEqual(result["goalId"], peer["id"])
                self.assertEqual(len(self.clients), 1)
                self.assertEqual(runner.status(self.db, peer["id"])["dispatchCount"], 0)
            finally:
                release.set()
            self.assertEqual(active.result()["state"], "action_processed")
        self.assertEqual(wake.cycle(self.path, clock=lambda: stamp+65),
                         dict(state="action_processed", goalId=peer["id"]))
        self.assertEqual(len(self.prompts()), 2)

    def test_unstarted_group_can_change_without_invalidating_locked_review(self):
        row = self.enroll(ChannelTasks(self.db).get_task(self.id))
        common = dict(deadline=self.contract["expiresAt"], width=1, capabilities=["research"])
        groups = [dict(common, key="root", steps=[]),
                  dict(common, key="one", parent="root", steps=["a"]),
                  dict(common, key="two", parent="root", steps=["b"])]
        row["organizationGroups"] = groups
        for _ in range(2):
            self.assertEqual(self.cycle()["state"], "action_processed")
        groups[2]["deadline"] -= 30
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task()["state"], "completed")
        self.assertEqual(len(self.prompts()), 2)

    def test_registered_group_cannot_switch_lease_directory_or_bypass_runner(self):
        import goal_review
        from channel_tasks import BlockedError
        row = self.enroll(ChannelTasks(self.db).get_task(self.id))
        row["organizationGroups"] = [dict(key="team", steps=["a","b"], capabilities=["research"],
                                          deadline=self.contract["expiresAt"], width=1, writes=["same.md"])]
        self.assertEqual(self.cycle()["state"], "action_processed")
        result = runner.tick(self.db, self.root/"other", self.id, auto_review=True)
        self.assertEqual(result["actions"][0]["action"], "organization_check")
        with self.assertRaises(BlockedError):
            goal_review.review_step(self.db, self.root, self.ids["a"],
                                    expected_revision=self.task()["revision"], factory=self.factory)
        self.assertEqual(len(self.prompts()), 1)

    def test_recompile_after_revision_uses_original_contract(self):
        from channels import goal_contract
        row = self.enroll(ChannelTasks(self.db).get_task(self.id))
        row["organizationGroups"] = [dict(key="team", steps=["a","b"], capabilities=["research"],
                                          deadline=self.contract["expiresAt"], width=1)]
        self.assertEqual(self.cycle()["state"], "action_processed")
        store = ChannelTasks(self.db)
        root = store.get_task(self.id)
        steps = self.contract["steps"]
        store.revise_goal_plan(self.id, steps=[steps[0], dict(steps[1], instruction="revised")],
                               expected_snapshot=goal_contract.plan_snapshot(store, root), evidence="scope")
        self.assertEqual(self.cycle()["state"], "action_processed")
        self.assertEqual(self.task()["textExecution"]["status"], "review_recorded")
        self.assertEqual(len(self.prompts()), 2)

    def test_untracked_inflight_step_cannot_be_rebound_to_a_new_custom_group(self):
        runner.tick(self.db, self.root, self.id, factory=self.factory)
        group = graph.Group("new", ("a", "b"), ("research",), time.time()+300, 1)
        report = graph.tick(self.db, self.root, self.id, groups=[group], factory=self.factory,
                            auto_review=True, limit=1)
        self.assertEqual(report["actions"], [{"action":"organization_check", "state":"requires_recheck"}])
        self.assertEqual(self.task()["textExecution"]["status"], "review_required")
        self.assertEqual(len(self.prompts()), 1)

    def test_malformed_host_policy_is_rejected_before_dispatch(self):
        row = self.enroll(ChannelTasks(self.db).get_task(self.id))
        base = dict(key="team", steps=["a","b"], capabilities=["research"],
                    deadline=self.contract["expiresAt"], width=1)
        for bad in [dict(reads="../outside"), dict(writes=["../outside"]), dict(width=True),
                    dict(deadline=-1), dict(unknown=True)]:
            with self.subTest(bad), self.assertRaises(ValueError):
                row["organizationGroups"] = [dict(base, **bad)]
                self.cycle()
        self.assertFalse(self.clients)

    def test_changed_project_still_blocks_finalize(self):
        row = self.enroll(ChannelTasks(self.db).get_task(self.id))
        for _ in range(2):
            self.assertEqual(self.cycle()["state"], "action_processed")
        row.update(acceptedCostMicros=30, projectId="changed")
        self.assertEqual(self.cycle()["state"], "recheck")
        self.assertEqual(self.task()["textExecution"]["status"], "review_recorded")
        self.assertEqual(len(self.prompts()), 2)
