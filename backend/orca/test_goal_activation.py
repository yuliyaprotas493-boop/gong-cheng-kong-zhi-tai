import json
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import goal_wakeup as gw
import test_goal_wakeup as base
from task_snapshot import SnapshotConflict


class ActivationTests(unittest.TestCase):
    setUp = base.WakeupTests.setUp
    write = base.WakeupTests.write

    def prepare(self):
        self.config['goals'] = []
        self.write()
        self.digest = 'a' * 64
        self.row = {'id': 'goal-a', 'channel_id': 'c', 'state': 'waiting',
                    'goalContract': {'version': 1, 'digest': self.digest,
                                     'contract': {'requestId': 'req', 'steps': [], 'expiresAt': time.time() + 1000}}}
        self.applied = []
        self.change = lambda: None
        self.blocked = False
        def apply(db, root, request, digest):
            self.applied.append((db, root, request, digest))
            if digest != self.digest:
                raise ValueError('wrong proposal')
            self.change()
            return {'goalId': self.row['id']}
        def guard(root):
            if self.blocked:
                raise ValueError('blocked')
        store = SimpleNamespace(_require_unblocked_ancestry=guard)
        modules = {'goal_planner': SimpleNamespace(apply=apply),
                   'goal_runner': SimpleNamespace(load_goal=lambda *_: (self.row, self.row['goalContract'], [])),
                   'channel_tasks': SimpleNamespace(ChannelTasks=lambda *_: store)}
        p = patch.dict(sys.modules, modules)
        p.start()
        self.addCleanup(p.stop)

    def activate(self, **kw):
        return gw.activate_plan(self.path, 'req', self.digest, **kw)

    def test_exact_apply_enroll_and_idempotent_replay(self):
        self.prepare()
        self.assertEqual(self.activate(auto_review=True, repair_limit=1)['state'], 'enrolled')
        enrollment = gw.read_config(self.path)['goals'][0]['enrollmentId']
        self.assertRegex(enrollment, '^[0-9a-f]{32}$')
        result = self.activate(auto_review=True, repair_limit=1)
        self.assertFalse(result['modelCallIssued'])
        self.assertEqual(len(self.applied), 2)
        config = gw.read_config(self.path)
        self.assertEqual(config['goals'], [{'id': 'goal-a', 'authorizationDigest': gw.authorization_digest(config['db'], self.row),
                                           'autoReview': True, 'repairLimit': 1, 'enrollmentId': enrollment}])

    def test_wrong_digest_never_enrolls(self):
        self.prepare()
        with self.assertRaises(ValueError):
            gw.activate_plan(self.path, 'req', 'b' * 64)
        self.assertEqual(gw.read_config(self.path)['goals'], [])

    def test_invalid_policy_rejected_before_apply(self):
        self.prepare()
        with self.assertRaises(ValueError): self.activate(repair_limit=4)
        self.assertEqual(self.applied, [])

    def test_manual_repair_policy_can_be_enrolled_without_auto_review(self):
        self.prepare()
        self.assertEqual(self.activate(auto_review=False, repair_limit=1)['state'], 'enrolled')
        self.assertEqual(gw.read_config(self.path)['goals'][0]['autoReview'], False)
        self.assertEqual(gw.read_config(self.path)['goals'][0]['repairLimit'], 1)

    def test_concurrent_config_change_does_not_overwrite(self):
        self.prepare()
        def edit():
            self.config['maxConcurrent'] = 2
            self.write()
        self.change = edit
        self.assertEqual(self.activate()['reason'], 'configuration_changed')
        self.assertEqual(gw.read_config(self.path)['maxConcurrent'], 2)
        self.change = lambda: None
        self.assertEqual(self.activate()['state'], 'enrolled')

    def test_pause_expiry_or_revision_prevents_enrollment(self):
        self.prepare()
        self.row['state'] = 'paused'
        self.assertEqual(self.activate()['state'], 'enrollment_pending')
        self.row['state'] = 'waiting'
        self.row['goalContract']['digest'] = 'c' * 64
        self.assertEqual(self.activate()['state'], 'enrollment_pending')
        self.row['goalContract']['digest'] = self.digest
        self.row['goalContract']['contract']['expiresAt'] = 1
        self.assertEqual(self.activate()['state'], 'enrollment_pending')
        self.assertEqual(gw.read_config(self.path)['goals'], [])

    def test_approval_blocks_enrollment(self):
        self.prepare()
        self.blocked = True
        self.assertEqual(self.activate()['reason'], 'goal_blocked')
        self.assertEqual(gw.read_config(self.path)['goals'], [])

    def test_existing_policy_not_overwritten(self):
        self.prepare()
        self.activate()
        self.assertEqual(self.activate(auto_review=True)['reason'], 'existing_policy_differs')
        self.assertFalse(gw.read_config(self.path)['goals'][0]['autoReview'])

    def test_commit_conflict_recoverable_without_overwrite(self):
        self.prepare()
        with patch.object(gw.JsonSnapshot, 'commit', side_effect=SnapshotConflict('changed')):
            self.assertEqual(self.activate()['state'], 'enrollment_pending')
        self.assertEqual(gw.read_config(self.path)['goals'], [])
        self.assertEqual(self.activate()['state'], 'enrolled')


if __name__ == '__main__': unittest.main()
