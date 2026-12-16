import unittest
from unittest.mock import patch
import subprocess
import dispatch


class DispatchSafety(unittest.TestCase):
    def test_sensitive_never_falls_back_to_unverified_retention(self):
        state = {'parked': {}, 'usage': {}}
        self.assertIsNone(dispatch.pick(['unknown-free'], state, True))
        self.assertEqual(dispatch.pick(['unknown-free'], state, False), 'unknown-free')
        verified = next(iter(dispatch.ZERO_RETENTION))
        self.assertEqual(dispatch.pick(['unknown-free', verified], state, True), verified)

    def run_batch(self, tasks, models, runner, state=None):
        state = state if state is not None else {'parked': {}, 'usage': {}}
        return dispatch.dispatch_batch(tasks, models, state, runner=runner, persist=lambda s: None, stagger=0), state

    def test_shared_limit_prevents_queued_calls(self):
        calls = []
        def runner(task, model):
            calls.append(task['id'])
            return {'id': task['id'], 'ok': False, 'limited': True}
        tasks = [{'id': str(i), 'prompt': 'test'} for i in range(5)]
        with patch.object(dispatch, 'OWN_BUCKET', set()):
            results, state = self.run_batch(tasks, ['a-free', 'b-free'], runner)
        self.assertEqual(calls, ['0'])
        self.assertEqual(results[0]['state'], 'needs_review')
        self.assertTrue(all(r['state'] == 'resource_waiting' for r in results[1:]))
        self.assertIn('shared', state['parked'])

    def test_safe_retry_uses_distinct_pool(self):
        calls = []
        def runner(task, model):
            calls.append(model)
            return {'id': task['id'], 'ok': model == 'b-free', 'limited': model == 'a-free'}
        with patch.object(dispatch, 'OWN_BUCKET', {'a-free'}):
            results, state = self.run_batch([{'id': '1', 'prompt': 'x', 'retry_safe': True}], ['a-free', 'b-free'], runner)
        self.assertEqual(calls, ['a-free', 'b-free'])
        self.assertEqual(results[0]['state'], 'completed')
        self.assertEqual(len(results[0]['attempts']), 2)
        self.assertIn('a-free', state['parked'])

    def test_no_replay_of_ambiguous_run(self):
        calls = []
        def runner(task, model):
            calls.append(model)
            return {'ok': False, 'limited': True}
        with patch.object(dispatch, 'OWN_BUCKET', {'a-free'}):
            results, _ = self.run_batch([{'id': '1', 'prompt': 'x'}], ['a-free', 'b-free'], runner)
        self.assertEqual(calls, ['a-free'])
        self.assertEqual(results[0]['state'], 'needs_review')

    def test_existing_cooldown_and_recovery(self):
        state = {'parked': {'shared': 200}, 'usage': {}}
        with patch.object(dispatch.time, 'time', return_value=100), patch.object(dispatch, 'OWN_BUCKET', set()):
            self.assertIsNone(dispatch.pick(['a-free'], state, False))
        with patch.object(dispatch.time, 'time', return_value=200), patch.object(dispatch, 'OWN_BUCKET', set()):
            self.assertEqual(dispatch.pick(['a-free'], state, False), 'a-free')

    def test_duplicate_ids_rejected_before_run(self):
        t = {'id': '1', 'prompt': 'x'}
        with self.assertRaises(ValueError):
            self.run_batch([t, t], ['a-free'], lambda *_: self.fail('should not run'))

    def test_successful_response_mentions_429(self):
        with patch.object(dispatch.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'HTTP 429 explanation', '')):
            result = dispatch.run_one({'id': '1', 'prompt': 'x'}, 'a-free')
        self.assertTrue(result['ok'])
        self.assertFalse(result['limited'])

    def test_sensitive_retry_cannot_fallback_to_unknown(self):
        verified = next(iter(dispatch.ZERO_RETENTION))
        calls = []
        def runner(task, model):
            calls.append(model)
            return {'ok': False, 'limited': True}
        with patch.object(dispatch, 'OWN_BUCKET', {verified}):
            results, _ = self.run_batch([{'id': '1', 'prompt': 'x', 'sensitive': True, 'retry_safe': True}],
                                        [verified, 'unknown-free'], runner)
        self.assertEqual(calls, [verified])
        self.assertEqual(results[0]['state'], 'resource_waiting')


if __name__ == '__main__':
    unittest.main()
