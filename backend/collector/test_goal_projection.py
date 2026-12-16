import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import goal_projection as gp


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'ledger.json'
        self.db.write_text('{}')
        self.path = self.db.with_name('config.json')
        self.config = {'db': str(self.db), 'goals': [{'id': 'g', 'authorizationDigest': 'auth'}]}
        self.root = {'id': 'g', 'instruction': 'secret original input'}
        self.goal = {'digest': 'plan'}
        self.task = {'id': 't', 'root': 'g', 'revision': 2, 'owner': 'bing.1', 'goalStep': {'key': 'work'},
                     'result': 'secret output', 'textExecution': {'outputDigest': 'out', 'invocation': 'inv'}}
        self.task['engineeringDelivery'] = {'schema': 'console-engineering-delivery/v1', 'outputDigest': 'out',
            'evidence': {'taskId': 't', 'goalId': 'g', 'taskRevision': 2, 'planDigest': 'plan', 'invocation': 'inv'},
            'patchApplyVerified': True, 'projectTestsVerified': False, 'published': False}
        self.status = {'phase': 'waiting_user_acceptance', 'dispatchCount': 1, 'maxDispatches': 2,
                       'steps': [{'id': 't', 'state': 'accepted'}]}
        mods = {'goal_wakeup': SimpleNamespace(read_config=lambda _: self.config, authorization_digest=lambda *_: 'auth'),
                'goal_runner': SimpleNamespace(load_goal=lambda *_: (self.root, self.goal, [self.task]), snapshot_status=lambda *_: self.status),
                'channel_tasks': SimpleNamespace(ChannelTasks=lambda _: object())}
        p = patch.dict('sys.modules', mods); p.start(); self.addCleanup(p.stop)

    def test_redacted_delivery_and_unchanged_ledger(self):
        out = gp.read_projection(self.path)
        self.assertEqual(out['state'], 'loaded')
        self.assertTrue(out['goals'][0]['steps'][0]['deliveryRecorded'])
        self.assertNotIn('secret', json.dumps(out))
        self.assertNotIn('auth', json.dumps(out))
        self.assertEqual(self.db.read_text(), '{}')

    def test_missing_ledger_unknown(self):
        self.db.unlink()
        self.assertEqual(gp.read_projection(self.path), {'state': 'missing', 'goals': []})
        self.assertFalse(self.db.exists())

    def test_unconfigured_and_relative_rejected(self):
        self.assertEqual(gp.read_projection('')['state'], 'unconfigured')
        self.assertEqual(gp.read_projection('relative')['state'], 'invalid')

    def test_revoked_authorization_hides_steps(self):
        self.config['goals'][0]['authorizationDigest'] = 'wrong'
        row = gp.read_projection(self.path)['goals'][0]
        self.assertEqual(row['phase'], 'authorization_changed')
        self.assertEqual(row['steps'], [])
        self.assertIsNone(row['dispatchCount'])

    def test_claim_not_online_or_delivered(self):
        self.status['phase'] = 'ready'
        self.status['steps'][0]['state'] = 'ready_recover'
        step = gp.read_projection(self.path)['goals'][0]['steps'][0]
        self.assertEqual(step['state'], 'ready_recover')
        self.assertFalse(step['deliveryRecorded'])

    def test_stale_delivery_not_credited(self):
        self.task['revision'] = 3
        self.assertFalse(gp.read_projection(self.path)['goals'][0]['steps'][0]['deliveryRecorded'])

    def test_invalid_phase_fails_closed(self):
        self.status['phase'] = 'made-up'
        self.assertEqual(gp.read_projection(self.path), {'state': 'invalid', 'goals': []})


if __name__ == '__main__':
    unittest.main()
