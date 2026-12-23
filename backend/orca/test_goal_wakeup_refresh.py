import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import goal_wakeup as gw
from result_scope import dispatch_state
import test_goal_wakeup as base


class WakeRefreshTests(unittest.TestCase):
    setUp = base.WakeupTests.setUp
    write = base.WakeupTests.write
    cycle = base.WakeupTests.cycle
    advance = base.WakeupTests.advance

    def test_approval_write_wakes_waiting_goal_early(self):
        self.config['goals'] = self.config['goals'][:1]
        self.write()
        self.cycle(inspect=lambda *_: 'waiting')
        self.now += 1
        Path(self.config['db']).write_text('new decision')
        self.assertEqual(self.cycle()['goalId'], 'a')

    def test_resource_configuration_wakes_waiting_goal_early(self):
        self.config['goals'] = self.config['goals'][:1]
        self.write()
        self.cycle(inspect=lambda *_: 'waiting')
        self.now += 1
        root = Path(self.config['dataDir'])
        root.mkdir()
        (root / 'model-sources.json').write_text('{}')
        self.assertEqual(self.cycle()['goalId'], 'a')

    def test_quota_update_wakes_waiting_goal_inspection(self):
        self.config['goals'] = self.config['goals'][:1]
        self.write()
        self.cycle(inspect=lambda *_: 'waiting')
        self.now += 1
        root = Path(self.config['dataDir'])
        root.mkdir()
        (root / 'quota-live.json').write_text('{}')
        self.assertEqual(self.cycle()['goalId'], 'a')

    def test_resume_and_review_policy_change_wake_early(self):
        self.config['goals'] = self.config['goals'][:1]
        self.write()
        self.cycle(inspect=lambda *_: 'paused')
        self.now += 1
        self.config['goals'][0]['autoReview'] = True
        self.write()
        self.assertEqual(self.cycle()['goalId'], 'a')

    def test_failure_backoff_not_bypassed_by_ledger_changes(self):
        self.config['goals'] = self.config['goals'][:1]
        self.write()
        def fail(*_):
            raise RuntimeError('test failure')
        self.assertEqual(self.cycle(advance=fail)['state'], 'execution_error')
        self.now += 1
        Path(self.config['db']).write_text('unrelated update')
        self.assertEqual(self.cycle()['state'], 'idle')
        self.assertEqual(self.calls, [])

    def fixture(self, count):
        # A real file identity is required for safely sharing a scan.
        Path(self.config['db']).write_text('{}')
        roots = {str(i): {'id': str(i), 'channel_id': 'c', 'state': 'waiting',
                          'goalContract': {'version': 1, 'originKind': 'manual', 'contract': {'steps': []}}} for i in range(count)}
        self.config['goals'] = [dict(id=k, authorizationDigest=gw.authorization_digest(self.config['db'], v),
                                     autoReview=False, repairLimit=0) for k, v in roots.items()]
        self.write()
        return roots

    def test_hundred_waiting_goals_share_one_ledger_load(self):
        roots = self.fixture(100)
        reads = []
        def scan(path, ids):
            reads.append((path, list(ids)))
            return object()
        def load(s, key):
            return roots[key], roots[key]['goalContract'], []
        modules = {'channel_tasks': SimpleNamespace(ChannelTasks=SimpleNamespace(scan_goals=scan)),
                   'goal_runner': SimpleNamespace(load_goal=load), 'goal_review': SimpleNamespace()}
        with patch.dict(sys.modules, modules):
            result = gw.cycle(self.path, advance=self.advance, clock=lambda: self.now)
        self.assertEqual(result['state'], 'idle')
        self.assertEqual(reads, [(self.config['db'], list(roots))])
        self.assertEqual(self.calls, [])

    def test_selected_goal_is_rechecked_using_fresh_snapshot(self):
        roots = self.fixture(1)
        reads = []
        def scan(path, ids):
            reads.append(('scan', path, list(ids)))
            return len(reads)
        def view(path, key):
            reads.append(('view', path, key))
            return len(reads)
        def load(s, key):
            root = dict(roots[key], state='waiting' if s == 1 else 'paused')
            return root, root['goalContract'], [{}]
        modules = {'channel_tasks': SimpleNamespace(ChannelTasks=SimpleNamespace(scan_goals=scan, goal_view=view)),
                   'goal_runner': SimpleNamespace(load_goal=load, step_state=lambda *_: 'ready', dispatch_state=dispatch_state),
                   'goal_review': SimpleNamespace()}
        with patch.dict(sys.modules, modules):
            result = gw.cycle(self.path, advance=self.advance, clock=lambda: self.now)
        self.assertEqual(result['state'], 'recheck')
        self.assertEqual(reads, [('scan', self.config['db'], ['0']), ('view', self.config['db'], '0')])
        self.assertEqual(self.calls, [])


if __name__ == '__main__': unittest.main()
