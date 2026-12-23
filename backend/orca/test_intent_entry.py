"""Private v1 adapter. Only the trusted host supplies mode and current grant."""
import unittest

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
        self.assertEqual(before, self.db.read_bytes())
        self.assertEqual(self.clients, [])
        self.assertEqual(account.status(self.root), {"enabled": False})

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
