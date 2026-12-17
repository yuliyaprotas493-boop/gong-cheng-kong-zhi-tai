import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engineering_artifact as ea
import engineering_delivery as ed
import engineering_worktree as ewt
import goal_engineering as ge
import goal_runner as gr
import goal_wakeup as wake
import mobile_goal
import reviewed_git
from channel_tasks import ChannelTasks
import model_resources as mr
import resource_config as cfg
from task_text import review_task
from test_model_resources import Fake, binding, policy
import test_goal_runner as runner_fixture


class MultiDeliveryTests(unittest.TestCase):
    def setUp(self):
        runner_fixture.GoalRunnerTests.setUp(self)
        revision = cfg.snapshot(self.root, mr)[3]
        sources = {"version": 1, "sources": [policy("oc", "opencode", "pool", "oc/model"),
                                                policy("cx", "codex", "pool-2", "cx/model")]}
        revision = cfg.change(self.root, mr, revision, sources=sources)
        cfg.change(self.root, mr, revision, seat="li_ritual.1",
                   bindings=[binding("cx", "codex", "cx/model")])
        self.source_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.source_tmp.cleanup)
        self.repo = Path(self.source_tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "src").mkdir()
        (self.repo / "docs").mkdir()
        (self.repo / "src/a.txt").write_text("A before\n")
        (self.repo / "docs/b.md").write_text("B before\n")
        self.git("add", "src/a.txt", "docs/b.md")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.destination_a = Path(self.source_tmp.name) / "delivery-a"
        self.destination_b = Path(self.source_tmp.name) / "delivery-b"
        self.output_a = json.dumps({"baseCommit": self.base, "changes": [{
            "path": "src/a.txt", "beforeSha256": ea.sha(b"A before\n"), "content": "A after\n"}]})
        self.output_b = json.dumps({"baseCommit": self.base, "changes": [{
            "path": "docs/b.md", "beforeSha256": ea.sha(b"B before\n"), "content": "B after\n"}]})
        self.contract["steps"][0]["instruction"] = "Produce A"
        self.contract["steps"][1]["instruction"] = "Produce B"
        self.contract["steps"][1]["dependsOn"] = []
        self.factory = self.output_factory
        self.create()
        launched = self.tick(limit=2, parallelism=2)
        self.assertEqual(len(launched["actions"]), 2, launched)
        self.assertEqual({item["receiptStatus"] for item in launched["actions"]}, {"review_required"}, launched)
        for key in ("a", "b"):
            task = self.task(key)
            review_task(self.db, self.root, task["id"], reviewer="menxia.1",
                        output_digest=task["textExecution"]["outputDigest"], approved=True,
                        evidence="parallel delivery test review", expected_revision=task["revision"])
        self.tick(limit=2, parallelism=2)

        self.root_task, self.goal, self.children = gr.load_goal(ChannelTasks(self.db), self.id)
        self.row = {"id": self.id, "authorizationDigest": wake.authorization_digest(self.db, self.root_task),
                    "autoReview": False, "repairLimit": 0,
                    "engineering": {"planDigest": self.goal["digest"], "baseCommit": self.base,
                                    "repo": str(self.repo), "deliveries": [
                                        {"taskId": self.ids["a"], "destination": str(self.destination_a),
                                         "allowedPaths": ["src/a.txt"]},
                                        {"taskId": self.ids["b"], "destination": str(self.destination_b),
                                         "allowedPaths": ["docs/b.md"]}]}}
        self.config = {"version": 1, "db": str(self.db), "dataDir": str(self.root), "goals": [self.row]}
        self.config_path = self.root / "wakeup.json"
        self.write_config()
        ge.validate(self.row["engineering"])

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout

    def output_factory(self, source, cwd):
        client = Fake(source)
        original = client.call

        def call(method, params, timeout):
            result = original(method, params, timeout)
            if method == "session/prompt":
                prompt = json.loads(params["prompt"][0]["text"])
                if prompt["instruction"] == "Produce A":
                    client.text_parts = [self.output_a]
                elif prompt["instruction"] == "Produce B":
                    client.text_parts = [self.output_b]
                else:
                    raise AssertionError("unexpected test step prompt")
            return result

        client.call = call
        self.clients.append(client)
        return client

    def write_config(self):
        self.config_path.write_text(json.dumps(self.config))
        os.chmod(self.config_path, 0o600)

    def create(self):
        return runner_fixture.GoalRunnerTests.create(self)

    def task(self, key):
        return runner_fixture.GoalRunnerTests.task(self, key)

    def tick(self, **kwargs):
        return runner_fixture.GoalRunnerTests.tick(self, **kwargs)

    def advance_deliveries(self):
        return ge.advance(self.config, self.row, self.config_path, wake.read_config, wake.authorization_digest)

    def results(self):
        return mobile_goal.execute(self.config_path, self.id, self.row["authorizationDigest"], "results", owner=True)

    def accept(self):
        result = self.results()
        return mobile_goal.execute(self.config_path, self.id, self.row["authorizationDigest"],
                                   "accept " + result["token"] + " all authorized deliveries verified",
                                   owner=True)

    def test_partial_real_delivery_retries_only_missing_task_and_accept_waits_for_all(self):
        initial = self.results()
        self.assertEqual([row["state"] for row in initial["deliveries"]], ["pending", "pending"])
        with self.assertRaises(ValueError):
            self.accept()

        original = ed.deliver
        calls = []

        def fail_second(*args, **kwargs):
            calls.append(args[2])
            if len(calls) == 2:
                raise ValueError("simulated interrupted second destination")
            return original(*args, **kwargs)

        with patch.object(ed, "deliver", side_effect=fail_second):
            partial = self.advance_deliveries()
        self.assertEqual([action["state"] for action in partial["actions"]],
                         ["delivery_recorded", "requires_recheck"])
        self.assertEqual(calls, [self.ids["a"], self.ids["b"]])
        view = self.results()
        self.assertEqual([row["state"] for row in view["deliveries"]], ["delivery_recorded", "pending"])
        self.assertEqual(len({row["deliveryId"] for row in view["deliveries"] if row["deliveryId"]}), 1)
        with self.assertRaises(ValueError):
            self.accept()

        retry = self.advance_deliveries()
        self.assertEqual(len(retry["actions"]), 1)
        self.assertEqual(retry["actions"][0]["taskId"], self.ids["b"])
        self.assertEqual(retry["actions"][0]["state"], "delivery_recorded")
        delivered = self.results()
        self.assertEqual([row["state"] for row in delivered["deliveries"]],
                         ["delivery_recorded", "delivery_recorded"])
        self.assertEqual(len({row["deliveryId"] for row in delivered["deliveries"]}), 2)
        delivery_a, delivery_b = [row["deliveryId"] for row in delivered["deliveries"]]
        tree_a = ewt.manage(self.config_path, self.id, delivery_a, "create")
        tree_b = ewt.manage(self.config_path, self.id, delivery_b, "create")
        self.assertTrue(tree_a["candidateIntact"])
        self.assertTrue(tree_b["candidateIntact"])
        self.assertNotEqual(tree_a["path"], tree_b["path"])
        self.assertEqual(ewt.manage(self.config_path, self.id, delivery_a, "list")["deliveryId"], delivery_a)
        bundle_a = reviewed_git.export(self.config_path, self.id, delivery_a)
        bundle_b = reviewed_git.export(self.config_path, self.id, delivery_b)
        self.assertNotEqual(bundle_a["commit"], bundle_b["commit"])
        self.assertTrue(Path(bundle_a["bundle"]).is_file())
        self.assertTrue(Path(bundle_b["bundle"]).is_file())
        self.assertEqual(self.accept()["recorded"], "accept")
        self.assertEqual((self.destination_a / "candidate/files/src/a.txt").read_text(), "A after\n")
        self.assertEqual((self.destination_b / "candidate/files/docs/b.md").read_text(), "B after\n")
        self.assertEqual(self.advance_deliveries(), None)

    def test_policy_rejects_duplicate_or_nested_destinations_and_path_allowlists(self):
        policy = self.row["engineering"]
        invalid = [
            {**policy, "deliveries": [policy["deliveries"][0], {**policy["deliveries"][1], "taskId": self.ids["a"]}]},
            {**policy, "deliveries": [policy["deliveries"][0], {**policy["deliveries"][1], "destination": str(self.destination_a / "nested")}]},
            {**policy, "deliveries": [policy["deliveries"][0], {**policy["deliveries"][1], "allowedPaths": ["src/a.txt/sub"]}]},
        ]
        for candidate in invalid:
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                ge.validate(candidate)


if __name__ == "__main__":
    unittest.main()
