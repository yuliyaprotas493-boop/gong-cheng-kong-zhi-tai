import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import goal_engineering as ge


class GoalEngineeringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = {'id': 'g', 'state': 'waiting'}
        self.goal = {'digest': 'a'*64, 'contract': {'expiresAt': 10**12}}
        self.task = {'id': 't', 'root': 'g', 'revision': 3, 'state': 'completed', 'textExecution': {'outputDigest': 'b'*64}}
        self.policy = {'taskId': 't', 'planDigest': 'a'*64, 'baseCommit': 'c'*40,
                       'repo': self.tmp.name, 'destination': str(Path(self.tmp.name)/'out'), 'allowedPaths': ['src/a.py']}
        self.row = {'id': 'g', 'authorizationDigest': 'auth', 'engineering': self.policy}
        self.config = {'db': 'db', 'dataDir': 'data', 'goals': [self.row]}
        self.current = copy.deepcopy(self.config)
        self.children = [self.task]
        self.store = SimpleNamespace(_require_unblocked_ancestry=lambda *_: None)
        self.calls = []
        self.state = 'accepted'
        self.auth = 'auth'
        self.revoke = False
        self.result = {'ledgerRecorded': True, 'patchApplyVerified': True}
        def deliver(*args, authorization_guard):
            self.calls.append(args)
            evidence = {'goalId': 'g', 'planDigest': 'a'*64, 'taskId': 't'}
            self.assertTrue(authorization_guard(evidence))
            self.assertFalse(authorization_guard({**evidence, 'planDigest': 'd'*64}))
            self.assertFalse(authorization_guard({**evidence, 'goalId': 'other'}))
            if self.revoke:
                self.current['goals'] = []
                self.assertFalse(authorization_guard(evidence))
                raise ValueError('withdrawn')
            return self.result
        mods = {'goal_runner': SimpleNamespace(load_goal=lambda *_: (self.root, self.goal, self.children), step_state=lambda *_: self.state),
                'channel_tasks': SimpleNamespace(ChannelTasks=lambda *_: self.store),
                'engineering_delivery': SimpleNamespace(deliver=deliver)}
        p = patch.dict(sys.modules, mods); p.start(); self.addCleanup(p.stop)

    def advance(self):
        return ge.advance(self.config, self.row, 'config', lambda _: self.current, lambda *_: self.auth)

    def test_exact_reviewed_delivery_and_no_duplicate(self):
        out = self.advance()
        self.assertEqual(out['actions'][0]['state'], 'delivery_recorded')
        self.assertEqual(self.calls[0][2:5], ('t', 3, 'b'*64))
        proof = {'schema': 'console-engineering-delivery/v1', 'baseCommit': 'c'*40,
                 'outputDigest': 'b'*64, 'patchSha256': 'e'*64, 'filesVerified': 1,
                 'patchApplyVerified': True, 'projectTestsVerified': False, 'published': False,
                 'evidence': {'goalId': 'g', 'taskId': 't', 'taskRevision': 3,
                              'planDigest': 'a'*64}}
        proof['deliveryId'] = hashlib.sha256(json.dumps(proof, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        self.task['engineeringDelivery'] = proof
        self.assertIsNone(self.advance())
        self.assertEqual(len(self.calls), 1)

    def test_disabled_and_unreviewed_no_call(self):
        self.state = 'review_required'
        self.assertIsNone(self.advance())
        self.row.pop('engineering')
        self.assertIsNone(self.advance())
        self.assertEqual(self.calls, [])

    def test_plan_or_authority_changed(self):
        self.goal['digest'] = 'd'*64
        self.assertIsNone(self.advance())
        self.goal['digest'] = 'a'*64
        self.auth = 'different'
        self.assertEqual(self.advance()['actions'][0]['state'], 'requires_recheck')
        self.assertEqual(self.calls, [])

    def test_paused_expired_and_retired_never_deliver(self):
        self.root['state'] = 'paused'
        self.assertIsNone(self.advance())
        self.root['state'] = 'waiting'
        self.goal['contract']['expiresAt'] = 0
        self.assertIsNone(self.advance())
        self.goal['contract']['expiresAt'] = 10**12
        self.children.clear()
        self.assertIsNone(self.advance())
        self.assertEqual(self.calls, [])

    def test_revocation_before_or_during_delivery(self):
        self.current['goals'] = []
        self.assertEqual(self.advance()['actions'][0]['state'], 'requires_recheck')
        self.assertEqual(self.calls, [])
        self.current = copy.deepcopy(self.config)
        self.revoke = True
        with self.assertRaises(ValueError): self.advance()
        self.assertEqual(len(self.calls), 1)

    def test_partial_result_not_success(self):
        self.result['ledgerRecorded'] = False
        self.assertEqual(self.advance()['actions'][0]['state'], 'requires_recheck')

    def test_invalid_policy_shapes_rejected_before_import(self):
        for key, value in [('baseCommit', 'main'), ('planDigest', 'bad'), ('repo', 'relative'), ('allowedPaths', []), ('allowedPaths', ['a','a']), ('taskId', '')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                ge.validate({**self.policy, key: value})

    def test_valid_policy_delegates_path_validation(self):
        def safe(path):
            if path == '../bad': raise ValueError('unsafe')
            return path
        with patch.dict(sys.modules, {'engineering_artifact': SimpleNamespace(safe_path=safe)}):
            ge.validate(self.policy)
            with self.assertRaises(ValueError): ge.validate({**self.policy, 'allowedPaths': ['../bad']})


if __name__ == '__main__':
    unittest.main()
