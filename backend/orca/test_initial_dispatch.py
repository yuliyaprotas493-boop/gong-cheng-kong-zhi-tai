from concurrent.futures import ThreadPoolExecutor
import os
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import dispatch_wave as waves


class OpeningTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, CONSOLE_FIRST_DISPATCH="1"))
        self.wave = SimpleNamespace(store=object(), first_grant=None)
        self.pool = self.enterContext(ThreadPoolExecutor(8))

    def run_wave(self, execute, n=8, initial=True):
        return waves.construct(self.pool, execute, list(range(n)), self.wave, initial)

    def test_release_at_grant_keeps_planner_order_and_full_concurrency(self):
        first = threading.Event()
        group = threading.Barrier(8, timeout=3)
        def launch(key):
            if key == 0:
                first.set()
                self.wave.first_grant.set()
            self.assertTrue(first.is_set())
            group.wait()
            return key
        self.assertEqual(self.run_wave(launch), list(range(8)))

    def test_blocked_setup_cannot_starve_peers(self):
        others = threading.Event()
        def launch(key):
            if not key:
                self.assertTrue(others.wait(2))
            else:
                others.set()
            return key
        self.assertEqual(self.run_wave(launch), list(range(8)))

    def test_failed_preflight_releases_peers_without_grant(self):
        def launch(key):
            return "recheck" if key == 0 else key
        self.assertEqual(self.run_wave(launch), ["recheck", *range(1, 8)])
        self.assertTrue(self.wave.first_grant.is_set())

    def test_small_later_rollback_and_active_ledger_keep_immediate_launch(self):
        self.assertEqual(self.run_wave(str, 4), ["0", "1", "2", "3"])
        self.assertIsNone(self.wave.first_grant)
        self.run_wave(str, initial=False)
        self.assertIsNone(self.wave.first_grant)
        with patch.dict(os.environ, CONSOLE_FIRST_DISPATCH="0"):
            self.run_wave(str)
        self.assertIsNone(self.wave.first_grant)
        self.wave.store = SimpleNamespace(_store=SimpleNamespace(baseline={}))
        self.run_wave(str)
        self.assertIsNone(self.wave.first_grant)
        self.wave = None
        self.assertEqual(self.run_wave(str), list(map(str, range(8))))
