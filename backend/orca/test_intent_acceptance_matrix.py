"""F01, F06, F07 at the host, persisted receipt and owner API boundaries."""
import json
import os
from dataclasses import asdict
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import decision_host as host
import decision_record as ledger
import decision_samples as samples
import goal_runner as runner
import goal_wakeup as wake
import intent_entry as entry
import intent_contract as local
import model_resources as resources
import resource_config as config
import spend_account as account
import test_decision_host as decisions
import test_goal_review as review
import test_goal_runner as goals
import test_model_resources as models
from channel_tasks import BlockedError, ChannelTasks
from test_budgeted_elastic import prices


class HostBoundary(unittest.TestCase):
    setUp = decisions.Chain.setUp
    intake = decisions.Chain.intake
    factory = decisions.Chain.factory
    prompts = decisions.Chain.prompts
    api = decisions.Chain.api
    begin = decisions.Chain.begin

    def test_discussion_survives_activation_and_restart(self):
        self.spec["mode"] = "discuss"
        before = self.db.read_bytes()
        first = self.intake("plan")
        self.assertEqual(first["state"], "advice_only")
        self.assertEqual(self.intake("commission"), first)
        script = """
import json, sys
import goal_intake
def forbidden(*args, **kwargs):
    raise AssertionError("discussion opened a client")
path, digest, text = json.load(sys.stdin)
print(json.dumps(goal_intake.process(path, "activate " + digest, text, factory=forbidden)))
"""
        digest = entry.digest(self.spec)
        replay = subprocess.check_output([sys.executable, "-c", script], text=True,
            input=json.dumps([str(self.policy_path), digest, self.envelope["originalInput"]]))
        self.assertEqual(json.loads(replay), first)
        path, _ = ledger._partition(self.db, self.rule["subject"], self.rule["project"])
        with ledger._open(path) as conn:
            versions = [json.loads(body)["version"] for body, in conn.execute("SELECT body FROM decisions")]
        self.assertCountEqual(versions, ["intent:rooms:" + digest, "rooms:" + digest])
        self.assertEqual(before, self.db.read_bytes())
        self.assertFalse(wake.read_config(self.path)["goals"])
        self.assertEqual(account.status(self.root)["heldMicros"], 0)
        self.assertFalse(self.clients)

    def test_owner_once_replay_keeps_prediction_and_history(self):
        self.begin()
        ids = host._ids(self.rule, self.version)
        original = host._sealed(self.db, ids)
        self.assertEqual(ledger.outcomes(self.db, **ids), [])
        choice = "干净重建"
        now = int(time.time()) + 2
        with patch.object(time, "time", return_value=now):
            for updated in (True, False):
                self.assertEqual(self.api("decision-choice", choice=choice, once=True), {"updated": updated})
            with self.assertRaises(ValueError):
                self.api("decision-choice", choice=choice, once=True, source="model")
            self.assertEqual(self.api("detail")["brain"]["rooms"]["responseState"], "once")
            self.api("decision-reveal")
            self.assertEqual(self.api("decision-choice", choice=choice, once=True), {"updated": False})
            with self.assertRaises(ValueError):
                self.api("decision-choice", choice=choice, once=False)
            with self.assertRaises(ValueError):
                self.api("decision-choice", choice="复用缓存", once=True)
            feedback = dict(track="professional", source="professional", sourceVersion=1, outcome="confirmed")
            for updated in (True, False):
                self.assertEqual(self.api("decision-feedback", **feedback), {"updated": updated})
        self.assertEqual(host._sealed(self.db, ids), original)
        events = ledger.outcomes(self.db, **ids)
        self.assertEqual([(e["choice"], e["scope"]) for e in events], [(choice, "once")])
        self.assertEqual(ledger.outcomes(self.db, **dict(ids, project="乙项目")), [])
        self.assertEqual(samples.history(self.db, host._scope(self.rule), now + 1)[1], ())
        self.assertEqual(samples.cases(self.db, host._scope(self.rule), now + 1), [])


class FixedAcceptance(unittest.TestCase):
    setUp = goals.GoalRunnerTests.setUp
    factory = review.GoalReviewTests.factory
    prompts = review.GoalReviewTests.prompts

    def _ready(self):
        self.contract["steps"] = self.contract["steps"][:1]
        sources, _, _, rev = config.snapshot(self.root, resources)
        sources["sources"].append(models.policy("cx", "codex", "review", "cx-model"))
        rev = config.change(self.root, resources, rev, sources=sources)
        config.change(self.root, resources, rev, seat="menxia.1",
                      bindings=[models.binding("cx", "codex", "cx-model")])
        self.verdict = json.dumps(dict(decision="approve", evidence="checked text", conditions=[]))
        self.behaviors = {}
        grant = entry.Grant("甲", "研究", str(self.db.resolve()), "work",
                            entry.digest(self.contract), 1, int(self.contract["expiresAt"]) + 1)
        _, row = entry.submit(self.db, "work", self.contract, subject="甲", project="研究",
                              mode="execute", grant=grant, generation=1)
        for _ in range(4):
            state = runner.tick(self.db, self.root, row["id"], factory=self.factory, auto_review=True)
            if state["phase"] == "waiting_user_acceptance":
                break
        self.assertEqual(state["phase"], "waiting_user_acceptance")
        task = ChannelTasks(self.db).get_task(row["goalContract"]["stepIds"]["a"])
        return row["id"], state["revision"], task["textExecution"]

    def _check(self, review):
        goal, revision, run = self._ready()
        key = (run["autoReview"] if review else run)["invocation"]
        path = self.root / "resource-receipts" / (key + ".json")
        receipt = json.loads(path.read_text())
        receipt["output"] += " "
        resources.atomic_json(path, receipt)
        with self.assertRaises(BlockedError):
            ChannelTasks(self.db).accept_goal(goal, expected_revision=revision, evidence="isolated test")
        self.assertNotEqual(ChannelTasks(self.db).get_task(goal)["state"], "completed")
        self.assertEqual(len(self.prompts()), 2)

    def test_changed_execution(self):
        self._check(False)

    def test_changed_review(self):
        self._check(True)


class LocalContract(unittest.TestCase):
    setUp = goals.GoalRunnerTests.setUp
    factory = review.GoalReviewTests.factory
    prompts = review.GoalReviewTests.prompts

    def _policy(self, mode="execute"):
        grant = entry.Grant("甲", "研究", str(self.db.resolve()), "work",
                            entry.digest(self.contract), 1, int(self.contract["expiresAt"]) + 1)
        return dict(mode=mode, contract=self.contract, grant=asdict(grant))

    def _write(self, policy):
        path = self.root / "fixed.json"
        path.touch(mode=0o600, exist_ok=True)
        path.write_text(json.dumps(policy))
        return path

    def _cli(self, path, *, rejected=False, **env):
        result = subprocess.run([sys.executable, str(Path(local.__file__).resolve()), "--policy", str(path)],
            cwd=self.root, capture_output=True, text=True, env=dict(os.environ, **env))
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, 1 if rejected else 0, result.stdout)
        if rejected:
            self.assertEqual(json.loads(result.stdout), {"state": "unconfirmed"})
        return json.loads(result.stdout)

    def test_generation_fences_request_even_after_decision_version_change(self):
        from channel_tasks import RevisionConflictError
        def submit(generation, version):
            grant = entry.Grant(**dict(self._policy()["grant"], generation=generation))
            return entry.submit(self.db, grant.channel, self.contract, subject=grant.subject,
                                project=grant.project, generation=generation, mode="execute",
                                version=version, grant=grant)[1]
        original = submit(7, "original")
        before = self.db.read_bytes()
        self.assertEqual(original["goalContract"]["intentGeneration"], 7)
        self.assertEqual(submit(7, "original"), original)
        with self.assertRaisesRegex(ValueError, "decision replay conflict"):
            submit(8, "original")
        with self.assertRaises(RevisionConflictError):
            submit(8, "revised")
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(self.clients)

    def test_discussion_no_grant_upgrade(self):
        before = self.db.read_bytes()
        path = self._write(self._policy("discuss"))
        self.assertEqual(self._cli(path), {"state": "discuss"})
        self.assertEqual(self._cli(path), {"state": "discuss"})
        self._cli(self._write(self._policy()), rejected=True)
        self.assertEqual(before, self.db.read_bytes())

    def test_untrusted_origin_or_mode_fails_closed(self):
        policy = self._policy()
        path = self._write(policy)
        self._cli(path, rejected=True, SSH_ORIGINAL_COMMAND="")
        self._cli(path.name, rejected=True)
        alias = self.root / "alias"
        alias.symlink_to(path)
        self._cli(alias, rejected=True)
        path.chmod(0o640)
        self._cli(path, rejected=True)
        path.chmod(0o600)
        path.write_text('{"mode":"discuss",' + json.dumps(policy)[1:])
        self._cli(path, rejected=True)
        for change in (dict(mode="accept"), dict(materials=[]), dict(autoReview=True),
                       dict(contract=dict(self.contract, originalInput="替换后的内容")),
                       dict(grant=dict(policy["grant"], expires=int(time.time()) - 1))):
            with self.subTest(fields=list(change)):
                with self.assertRaises((PermissionError, ValueError)):
                    local.register(self._write(dict(policy, **change)))
        for change in (dict(allowSubscription=True), dict(contextFiles={"shared/a.txt": "私有"}),
                       dict(expiresAt=int(time.time()) - 1)):
            with patch.dict(self.contract, change), self.assertRaises((PermissionError, ValueError)):
                local.register(self._write(self._policy()))
        self.assertFalse(ChannelTasks(self.db).list_tasks())
        self.assertFalse((self.root / ".decisions").exists())

    def test_f06_local_registration_and_six_simulated_sends(self):
        steps = self.contract["steps"]
        steps[1].update(dependsOn=[], instruction="可靠性")
        steps.append(dict(steps[1], key="c", dependsOn=["a", "b"], instruction="汇总"))
        sources, _, _, rev = config.snapshot(self.root, resources)
        sources["sources"].append(models.policy("alt", "opencode", "pool2", "alt/model"))
        sources["sources"].append(models.policy("cx", "codex", "review", "cx-model"))
        rev = config.change(self.root, resources, rev, sources=sources)
        rev = config.change(self.root, resources, rev, seat="li_ritual.1",
                            bindings=[models.binding("alt", "opencode", "alt/model")])
        config.change(self.root, resources, rev, seat="menxia.1",
                      bindings=[models.binding("cx", "codex", "cx-model")])
        self.verdict = json.dumps(dict(decision="approve", evidence="checked text", conditions=[]))
        self.behaviors = {}
        budget = prices(1_000_000, ("oc", "oc/model", 100_000), ("cx", "cx-model", 100_000),
                        ("alt", "alt/model", 100_000))
        budget.update(unit="CREDIT", scopeLimits=dict(version=1, requests=[
            dict(scope=account.scope(self.db, self.contract), capMicros=600_000)]))
        account.configure(self.root, budget, expected_revision=0)
        path = self._write(self._policy())
        original = path.read_bytes()
        result = self._cli(path)
        goal = result["goalId"]
        self.assertEqual(result, {"state": "registered", "goalId": goal})
        self.assertEqual(self._cli(path), result)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(len(ChannelTasks(self.db).list_tasks()), 4)
        self.assertEqual(account.status(self.root)["heldMicros"], 0)
        self.assertEqual(runner.status(self.db, goal)["dispatchCount"], 0)
        for i in range(12):
            state = runner.tick(self.db, self.root, goal, factory=self.factory, auto_review=True, parallelism=2)
            if i == 0:
                self.assertEqual(state["dispatchCount"], 2)
            if state["phase"] == "waiting_user_acceptance":
                break
        self.assertEqual(state["phase"], "waiting_user_acceptance")
        self.assertEqual(state["dispatchCount"], 3)
        self.assertCountEqual([source for source, _ in self.prompts()], ["oc", "alt", "alt", "cx", "cx", "cx"])
        self.assertEqual(account.status(self.root)["heldMicros"], 600_000)
        store = ChannelTasks(self.db)
        invocations = []
        for task in store.get_task(goal)["goalContract"]["stepIds"].values():
            run = store.get_task(task)["textExecution"]
            invocations.extend([run["invocation"], run["autoReview"]["invocation"]])
        self.assertEqual(len(set(invocations)), 6)
        with self.assertRaises(BlockedError):
            store.accept_goal(goal, expected_revision=state["revision"], evidence="")
        store.accept_goal(goal, expected_revision=state["revision"], evidence="isolated test only")
        self.assertEqual(runner.status(self.db, goal)["phase"], "user_accepted")
