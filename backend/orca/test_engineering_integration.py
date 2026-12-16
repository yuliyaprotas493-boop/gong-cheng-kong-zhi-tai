"""Real ledger, real Git, simulated model boundary; no external calls."""
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import engineering_artifact as ea
import goal_runner as gr
import goal_wakeup as gw
from channel_tasks import ChannelTasks
import test_goal_runner as fixture


class EngineeringIntegrationTests(unittest.TestCase):
    setUp = fixture.GoalRunnerTests.setUp
    create = fixture.GoalRunnerTests.create
    task = fixture.GoalRunnerTests.task
    approve = fixture.GoalRunnerTests.approve
    prompts = fixture.GoalRunnerTests.prompts

    def prepare(self):
        self.repo = self.root / 'project'
        self.repo.mkdir()
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True)
        self.git = git
        git('init', '-q')
        git('config', 'user.name', 'Offline integration')
        git('config', 'user.email', 'test@example.invalid')
        (self.repo / 'a.txt').write_text('old\n')
        git('add', '.')
        git('commit', '-qm', 'baseline')
        self.base = git('rev-parse', 'HEAD').strip()
        self.output = json.dumps({'baseCommit': self.base, 'changes': [
            {'path': 'a.txt', 'beforeSha256': ea.sha(b'old\n'), 'content': 'new\n'}]})
        self.contract['steps'] = self.contract['steps'][:1]
        self.contract['steps'][0]['instruction'] = 'Produce reviewed a.txt change as JSON'
        root = self.create()
        self.dest = self.root / 'delivery'
        self.path = self.root / 'goal-autorun.json'
        self.row = {'id': self.id, 'authorizationDigest': gw.authorization_digest(self.db, root),
                    'autoReview': False, 'repairLimit': 0, 'engineering': {
                    'stepKey': 'a', 'planDigest': root['goalContract']['digest'],
                    'repo': str(self.repo), 'destination': str(self.dest),
                    'baseCommit': self.base, 'allowedPaths': ['a.txt']}}
        self.config = {'version': 1, 'db': str(self.db), 'dataDir': str(self.root), 'goals': [self.row]}
        self.save_config()
        def factory(source, cwd):
            client = fixture.GoalRunnerTests.factory(self, source, cwd)
            original = client.call
            def call(method, params, timeout):
                result = original(method, params, timeout)
                if method == 'session/prompt':
                    client.text_parts = [self.output]
                return result
            client.call = call
            return client
        gr.tick(self.db, self.root, self.id, limit=1, factory=factory)
        self.approve('a')
        gr.tick(self.db, self.root, self.id, limit=1, factory=factory)
        self.assertEqual(self.task('a')['state'], 'completed')

    def save_config(self):
        self.path.write_text(json.dumps(self.config))

    def test_delivery_through_existing_wakeup_and_real_ledger(self):
        self.prepare()
        self.assertEqual(gw.inspect_goal(self.config, self.row), 'ready')
        before = gr.status(self.db, self.id)
        self.assertEqual(gw.cycle(self.path)['state'], 'action_processed')
        after = gr.status(self.db, self.id)
        proof = self.task('a')['engineeringDelivery']
        self.assertTrue(proof['patchApplyVerified'])
        self.assertFalse(proof['projectTestsVerified'])
        self.assertFalse(proof['published'])
        self.assertEqual(json.loads((self.dest / 'delivery.json').read_text()), proof)
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertEqual(after['dispatchCount'], before['dispatchCount'])
        self.assertEqual(after['phase'], 'waiting_user_acceptance')
        self.assertEqual(gw.inspect_goal(self.config, self.row), 'waiting')
        self.assertEqual(len(self.prompts()), 1)

    def test_pause_or_changed_plan_never_delivers(self):
        self.prepare()
        ChannelTasks(self.db).pause(self.id)
        self.assertEqual(gw.inspect_goal(self.config, self.row), 'paused')
        self.assertFalse(self.dest.exists())
        ChannelTasks(self.db).resume(self.id)
        self.row['engineering']['planDigest'] = '0' * 64
        self.save_config()
        with self.assertRaises(ValueError):
            gw.inspect_goal(self.config, self.row)
        self.assertFalse(self.dest.exists())

    def test_revoked_host_policy_never_delivers(self):
        self.prepare()
        config = json.loads(json.dumps(self.config))
        self.config['goals'] = []
        self.save_config()
        result = gw.advance_goal(config, config['goals'][0], config_path=self.path)
        self.assertEqual(result['actions'][0]['state'], 'requires_recheck')
        self.assertFalse(self.dest.exists())


if __name__ == '__main__':
    unittest.main()
