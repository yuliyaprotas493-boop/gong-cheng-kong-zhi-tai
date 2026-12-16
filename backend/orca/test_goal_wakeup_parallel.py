import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import goal_wakeup as gw
import test_goal_wakeup as base


class ParallelWakeupTests(unittest.TestCase):
    setUp = base.WakeupTests.setUp
    write = base.WakeupTests.write
    cycle = base.WakeupTests.cycle
    advance = base.WakeupTests.advance

    def test_fast_goal_finishes_while_slow_goal_still_running(self):
        self.config['maxConcurrent'] = 2
        self.write()
        started, release = threading.Event(), threading.Event()
        def work(config, row):
            if row['id'] == 'a':
                started.set()
                if not release.wait(5):
                    raise RuntimeError('test timeout')
            return {'actions': [{'state': 'waiting'}]}
        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(self.cycle, advance=work)
            try:
                self.assertTrue(started.wait(3))
                fast = pool.submit(self.cycle, advance=work).result(timeout=3)
                self.assertEqual(fast['goalId'], 'b')
                self.assertFalse(slow.done())
            finally:
                release.set()
            self.assertEqual(slow.result(timeout=3)['goalId'], 'a')
        state = json.loads(Path(str(self.path)+'.state.json').read_text())
        self.assertEqual({k:v['state'] for k,v in state['last'].items()}, {'a':'action_processed','b':'action_processed'})

    def test_same_goal_cannot_dispatch_twice_even_after_backoff(self):
        self.config['maxConcurrent'] = 2
        self.config['goals'] = self.config['goals'][:1]
        self.write()
        started, release = threading.Event(), threading.Event()
        def work(*_):
            started.set()
            release.wait(5)
            return {'actions':[{'state':'waiting'}]}
        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(self.cycle, advance=work)
            try:
                self.assertTrue(started.wait(3))
                self.now += 120
                self.assertEqual(self.cycle()['state'],'idle')
                self.assertEqual(self.calls,[])
            finally:
                release.set()
            slow.result(timeout=3)

    def test_lowered_limit_counts_active_slot(self):
        self.config['maxConcurrent'] = 2
        self.write()
        started, release = threading.Event(), threading.Event()
        def work(*_):
            started.set()
            release.wait(5)
            return {'actions':[{'state':'waiting'}]}
        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(self.cycle, advance=work)
            try:
                self.assertTrue(started.wait(3))
                self.config['maxConcurrent'] = 1
                self.write()
                self.assertEqual(self.cycle()['state'],'busy')
            finally:
                release.set()
            slow.result(timeout=3)

    def test_success_can_chain_without_fixed_sleep(self):
        self.config['goals'] = self.config['goals'][:1]
        self.write()
        self.assertEqual(self.cycle()['state'],'action_processed')
        self.assertEqual(self.cycle()['state'],'action_processed')
        self.assertEqual(self.calls,['a','a'])

    def test_burst_reuses_worker_until_no_ready_action(self):
        calls=[]
        def one(path):
            calls.append(path)
            return {'state':'action_processed' if len(calls)<4 else 'idle'}
        with patch.object(gw.time,'sleep') as sleep:
            gw.serve(self.path,cycle_fn=one)
        self.assertEqual(len(calls),4)
        sleep.assert_not_called()

    def test_invalid_capacity_is_rejected(self):
        for value in (0,5,True,'2'):
            self.config['maxConcurrent']=value
            self.write()
            with self.assertRaises(ValueError): self.cycle()
        self.assertEqual(self.calls,[])


if __name__ == '__main__': unittest.main()
