import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import test_goal_runner_scan as base
import test_goal_wakeup as wake_base
import goal_wakeup as gw


class GoalParallelTests(unittest.TestCase):
    setUp = base.RunnerScanTests.setUp
    add = base.RunnerScanTests.add
    run_task = base.RunnerScanTests.run_task
    finalize = base.RunnerScanTests.finalize
    tick = base.RunnerScanTests.tick

    def setup_two(self):
        self.add('a')
        self.add('b')
        self.tasks['b']['owner'] = 'bing.2'

    def test_independent_steps_overlap(self):
        self.setup_two()
        started, fast, release = threading.Event(), threading.Event(), threading.Event()
        def work(db, data, key, **kw):
            if key == 'a':
                started.set()
                if not release.wait(5):
                    raise RuntimeError('timeout')
            else:
                if not started.wait(3):
                    raise RuntimeError('timeout')
                fast.set()
            return self.run_task(db, data, key, **kw)
        self.tt.run_task = work
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.tick, parallelism=2)
            try:
                self.assertTrue(fast.wait(3))
                self.assertFalse(future.done())
            finally:
                release.set()
            report = future.result(timeout=3)
        self.assertEqual(len(report['actions']), 2)
        self.assertEqual({k for _,k in self.calls}, {'a','b'})

    def test_dependency_not_released_by_unreviewed_output(self):
        self.setup_two()
        self.tasks['b']['deps'] = ['a']
        self.tick(parallelism=2)
        self.assertEqual(self.calls, [('run','a')])

    def test_same_seat_not_in_parallel_batch(self):
        self.add('a'); self.add('b')
        with patch.object(self.gr, 'ThreadPoolExecutor') as executor:
            self.tick(parallelism=2)
            executor.assert_not_called()
        self.assertEqual(self.calls, [('run','a'),('run','b')])

    def test_remaining_budget_fences_parallel_batch(self):
        self.setup_two()
        self.root['goalContract']['dispatchCount'] = 99
        with patch.object(self.gr,'ThreadPoolExecutor') as executor:
            self.tick(limit=1,parallelism=4)
            executor.assert_not_called()
        self.assertEqual(self.calls,[('run','a')])

    def test_review_and_finalization_precede_parallel_batch(self):
        self.setup_two(); self.add('c','review_recorded','waiting')
        with patch.object(self.gr,'ThreadPoolExecutor') as executor:
            self.tick(parallelism=2)
            executor.assert_not_called()
        self.assertIn(('finalize','c'),self.calls)

    def test_default_and_invalid_parallelism(self):
        self.setup_two()
        with patch.object(self.gr,'ThreadPoolExecutor') as executor:
            self.tick()
            executor.assert_not_called()
        for invalid in (0,5,True):
            with self.assertRaises(ValueError): self.tick(parallelism=invalid)


class WakeParallelPolicyTests(unittest.TestCase):
    setUp = wake_base.WakeupTests.setUp
    write = wake_base.WakeupTests.write

    def test_combined_config_limit(self):
        self.config.update(maxConcurrent=2,stepParallelism=2)
        self.write()
        self.assertEqual(gw.read_config(self.path)['stepParallelism'],2)
        for value in (0,3,True):
            self.config['stepParallelism']=value
            self.write()
            with self.assertRaises(ValueError): gw.read_config(self.path)

    def test_wake_propagates_explicit_parallelism(self):
        from types import SimpleNamespace
        import sys
        self.config.update(maxConcurrent=1,stepParallelism=3)
        calls=[]
        with patch.dict(sys.modules,{'goal_runner':SimpleNamespace(tick=lambda *a,**kw:calls.append(kw))}):
            gw.advance_goal(self.config,self.config['goals'][0])
        self.assertEqual(calls[0]['parallelism'],3)
        self.assertEqual(calls[0]['limit'],3)


if __name__ == '__main__': unittest.main()
