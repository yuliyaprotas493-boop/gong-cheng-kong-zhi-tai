"""Private v1 adapter. Only the trusted host supplies mode and current grant."""
import unittest
import subprocess
import sys
import json
import time
import goal_runner as runner
import resource_config as config
import model_resources as resources
import test_goal_review as review
import test_model_resources as models
from channel_tasks import ChannelTasks

import spend_account as account
import test_goal_runner as goals
from test_spend_account import policy


class Entry(unittest.TestCase):
    setUp = goals.GoalRunnerTests.setUp

    def test_discuss_overrides_preference(self):
        from intent_entry import decide
        before = self.db.read_bytes()
        args = dict(subject="甲", project="研究", mode="discuss", generation=1,
                    grant=None, preference="execute", now=100)
        first = decide(self.db, "work", self.contract, **args)
        self.assertFalse(first["action_allowed"])
        self.assertEqual(first, decide(self.db, "work", self.contract, **dict(args, now=101)))
        script = """import json, sys
from intent_entry import submit
db, contract, context = json.load(sys.stdin)
decision, row = submit(db, "work", contract, **context)
assert row is None
print(json.dumps(decision))"""
        replay = subprocess.check_output([sys.executable, "-c", script], text=True,
                                         input=json.dumps([str(self.db), self.contract, args]))
        self.assertEqual(first, json.loads(replay))
        self.assertEqual(before, self.db.read_bytes())
        self.assertEqual(self.clients, [])
        self.assertEqual(account.status(self.root), {"enabled": False})

    def test_grant_must_cover_entire_contract(self):
        from intent_entry import submit, Grant, digest
        now = int(time.time())
        grant = Grant("甲", "研究", str(self.db.resolve()), "work", digest(self.contract), 1, now+5)
        decision, goal = submit(self.db, "work", self.contract, subject="甲", project="研究",
                                generation=1, mode="execute", grant=grant, now=now)
        self.assertEqual(decision["stop_reason"], "grant_too_short")
        self.assertIsNone(goal)
        self.assertEqual(ChannelTasks(self.db).list_tasks(), [])

    def test_replay_requires_same_private_owner(self):
        from intent_entry import submit, Grant, digest
        from channel_tasks import RevisionConflictError
        def run(subject, project):
            grant = Grant(subject, project, str(self.db.resolve()), "work", digest(self.contract), 1,
                          int(self.contract["expiresAt"])+1)
            return submit(self.db, "work", self.contract, subject=subject, project=project,
                          generation=1, mode="execute", grant=grant)[1]
        goal = run("甲", "研究")
        self.assertEqual(run("甲", "研究"), goal)
        for pair in (("乙", "研究"), ("甲", "其他")):
            with self.assertRaises(RevisionConflictError):
                run(*pair)
        with self.assertRaises(RevisionConflictError):
            ChannelTasks(self.db).create_goal("work", self.contract)

    def test_global_balance_cannot_override_request(self):
        scope = account.scope(self.db, self.contract)
        config = dict(policy(), unit="CREDIT", scopeLimits={"version": 1, "requests": [
            {"scope": scope, "capMicros": 600000}]})
        account.configure(self.root, config, expected_revision=0)
        hold, reason = account.reserve(self.root, {"sourceId": "oc", "model": "oc/model"},
                                       {"funding": "free"}, "call-1", "a"*64, scope)
        self.assertIsNone(hold)
        self.assertTrue(reason)
        self.assertEqual(account.status(self.root)["heldMicros"], 0)

    def test_fail_closed(self):
        from intent_entry import submit, Grant, digest
        grant = Grant("甲", "研究", str(self.db.resolve()), "work", digest(self.contract), 1, 110)
        before = self.db.read_bytes()
        for i, mode in enumerate(["suggest", "pause", "correct", "accept", "bogus", "execute", "execute"]):
            result, row = submit(self.db, "work", self.contract, subject="甲", project="研究",
                                 grant=grant, mode=mode, generation=2 if i == 5 else 1,
                                 now=110 if i == 6 else 100, version=str(i))
            self.assertIsNone(row)
            self.assertFalse(result["action_allowed"])
        self.assertEqual(before, self.db.read_bytes())


class FixedContract(unittest.TestCase):
    setUp = goals.GoalRunnerTests.setUp
    factory = review.GoalReviewTests.factory
    prompts = review.GoalReviewTests.prompts

    def test_revocation_blocks_existing_goal(self):
        from intent_entry import submit, Grant, digest
        from scoped_memory import Scope, ScopedMemory, Fact
        now = int(time.time())
        scope = Scope("甲", "研究", "zhongshu.1", "decision", 1)
        memory = ScopedMemory()
        memory.grant(scope, expires_at=now+600)
        memory.put(scope, Fact("task", 1, "私有材料", "request"))
        self.contract.update(expiresAt=now+600, contextFiles={"shared/a.txt": "私有材料"})
        args = dict(subject="甲", project="研究", mode="execute", generation=1,
                    grant=Grant("甲", "研究", str(self.db.resolve()), "work", digest(self.contract), 1, now+600),
                    materials=(memory, scope, ("task",)))
        _, row = submit(self.db, "work", self.contract, **args)
        memory.revoke(scope)
        with self.assertRaises(PermissionError):
            submit(self.db, "work", self.contract, **args)
        for auto in (True, False):
            runner.tick(self.db, self.root, row["id"], factory=self.factory, auto_review=auto)
        self.assertFalse(self.clients)
        self.assertEqual(runner.status(self.db, row["id"])["dispatchCount"], 0)
        other = ScopedMemory()
        other.grant(scope, expires_at=now+600)
        other.put(scope, Fact("task", 1, "私有材料", "request"))
        with self.assertRaisesRegex(ValueError, "retired"):
            submit(self.db, "work", self.contract, **dict(args, materials=(other, scope, ("task",))))

    def test_f06(self):
        from intent_entry import submit, Grant, digest
        from scoped_memory import Scope, ScopedMemory, Fact
        now = int(time.time())
        scope = Scope("甲", "研究", "zhongshu.1", "decision", 1)
        memory = ScopedMemory()
        memory.grant(scope, expires_at=now+600)
        memory.put(scope, Fact("task", 1, "仅文本", "request"))
        self.contract["expiresAt"] = now + 600
        steps = self.contract["steps"]
        steps[0]["instruction"] = "性能"
        steps[1].update(dependsOn=[], instruction="可靠性")
        steps.append(dict(steps[1], key="c", dependsOn=["a", "b"], instruction="汇总"))
        grant = Grant("甲", "研究", str(self.db.resolve()), "work", digest(self.contract), 1, now+600)
        args = dict(subject="甲", project="研究", grant=grant, mode="execute", generation=1,
                    materials=(memory, scope, ("task",)))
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
        budget = dict(policy(reserve=100000), unit="CREDIT", scopeLimits={"version": 1,
                      "requests": [{"scope": account.scope(self.db, self.contract), "capMicros": 600000}]})
        budget["routes"][1]["model"] = "cx-model"
        budget["routes"].append(dict(budget["routes"][0], sourceId="alt", model="alt/model"))
        account.configure(self.root, budget, expected_revision=0)
        decision, row = submit(self.db, "work", self.contract, **args)
        self.assertTrue(decision["action_allowed"])
        for i in range(12):
            state = runner.tick(self.db, self.root, row["id"], factory=self.factory,
                                auto_review=True, parallelism=2)
            if i == 0:
                self.assertEqual(state["dispatchCount"], 2, state["actions"])
            if state["phase"] == "waiting_user_acceptance":
                break
        self.assertEqual(state["phase"], "waiting_user_acceptance", state["actions"])
        self.assertCountEqual([s for s, _ in self.prompts()], ["oc", "alt", "alt", "cx", "cx", "cx"])
        self.assertEqual(account.status(self.root)["heldMicros"], 600000)
        ChannelTasks(self.db).accept_goal(row["id"], expected_revision=state["revision"],
                                         evidence="isolated test acceptance")
        self.assertEqual(runner.status(self.db, row["id"])["phase"], "user_accepted")
