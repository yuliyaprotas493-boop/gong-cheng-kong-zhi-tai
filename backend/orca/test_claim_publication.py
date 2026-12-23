"""Stage actual waiting workers with events. No sleep or scheduling assumptions."""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Event
import unittest
from unittest.mock import patch

import test_dispatch_wave as fixture
from channel_tasks import BlockedError, ChannelTasks, RevisionConflictError


class Pending(list):
    def __init__(self):
        super().__init__()
        self.arrivals = [Event() for _ in range(5)]

    def append(self, request):
        super().append(request)
        self.arrivals[sum(e.is_set() for e in self.arrivals)].set()


class Publication(unittest.TestCase):
    setup_pool = fixture.WaveTests.setup_pool
    create = fixture.WaveTests.create
    task = fixture.WaveTests.task
    claim = fixture.WaveTests.claim

    def setUp(self):
        self.enterContext(patch.dict(os.environ, CONSOLE_CLAIM_JOIN="1"))
        fixture.WaveTests.setUp(self)
        self.wave.pending = Pending()
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=5))
        self.saves = self.enterContext(patch.object(self.store, "save", wraps=self.store.save))
        self.checked = []

    def submit(self, request, *, after=None):
        def perform(draft, valid):
            self.checked.append(request.task_id)
            result = request.callback(draft, valid)
            if after:
                after()
            return result
        f = self.pool.submit(self.wave.call, request.phase, request.task_id, perform, request.generation)
        return f

    def wait_for(self, n):
        self.assertTrue(self.wave.pending.arrivals[n-1].wait(4))

    def pair(self, *, second=None, after=None):
        a = self.submit(self.claim("s0"), after=lambda: self.wait_for(2))
        self.wait_for(1)
        b = self.submit(second or self.claim("s1"), after=after)
        return a, b

    def committed(self, count):
        self.assertFalse(self.wave.pending)
        root = ChannelTasks(self.db).get_task(self.id)
        self.assertEqual(root["goalContract"]["dispatchCount"], count)

    def test_claim_arriving_in_draft_shares_publication(self):
        a, b = self.pair()
        results = [f.result(timeout=5)[0] for f in (a, b)]
        self.assertEqual(len({t["textExecution"]["invocation"] for t in results}), 2)
        self.assertEqual(self.checked, [self.ids["s0"], self.ids["s1"]])
        self.assertEqual(self.saves.call_count, 1)
        self.committed(2)

    def test_disabled_keeps_separate_publications(self):
        with patch.dict(os.environ, CONSOLE_CLAIM_JOIN="0"):
            for future in self.pair():
                future.result(timeout=5)
        self.assertEqual(self.saves.call_count, 2)
        self.committed(2)

    def test_one_scan_only_then_oldest_other_phase_proceeds(self):
        a = self.submit(self.claim("s0"), after=lambda: self.wait_for(3))
        self.wait_for(1)
        probe = self.pool.submit(self.wave.call, "inspect", self.ids["s3"],
                                 lambda s: s.get_task(self.id)["goalContract"]["dispatchCount"])
        self.wait_for(2)
        joined = Event()
        def after_join():
            joined.set()
            self.wait_for(4)
        b = self.submit(self.claim("s1"), after=after_join)
        self.assertTrue(joined.wait(4))
        c = self.submit(self.claim("s2"))
        for f in (a, b, c):
            f.result(timeout=5)
        self.assertEqual(probe.result(timeout=5), 2)
        self.assertEqual(self.saves.call_count, 2)
        self.committed(3)

    def test_other_generation_is_never_admitted(self):
        other = self.claim("s1")
        other.generation = "different"
        a, b = self.pair(second=other)
        a.result(timeout=5)
        with self.assertRaises(BlockedError):
            b.result(timeout=5)
        self.assertEqual(self.checked, [self.ids["s0"]])
        self.committed(1)

    def test_joined_rejected_child_rolls_back_without_losing_first(self):
        a, b = self.pair(second=self.claim("s1", block=True))
        a.result(timeout=5)
        with self.assertRaises(BlockedError):
            b.result(timeout=5)
        self.assertNotIn("textExecution", self.task("s1"))
        self.committed(1)

    def test_joined_revocation_blocks_entire_publication(self):
        path = self.root/"organization.json"
        a, b = self.pair(after=lambda: path.write_bytes(path.read_bytes()))
        for f in (a, b):
            with self.assertRaises(BlockedError):
                f.result(timeout=5)
        self.assertEqual(self.saves.call_count, 0)
        self.committed(0)

    def test_cas_replays_exact_group_without_joining_again(self):
        first = Event()
        def conflict():
            if not first.is_set():
                first.set()
                self.wait_for(3)
                ChannelTasks(self.db).pause(self.ids["s1"])
        a, b = self.pair(after=conflict)
        self.assertTrue(first.wait(4))
        c = self.submit(self.claim("s2"))
        a.result(timeout=5)
        with self.assertRaises(RevisionConflictError):
            b.result(timeout=5)
        c.result(timeout=5)
        self.assertEqual(self.saves.call_count, 3)
        self.assertEqual(self.task("s1")["state"], "paused")
        self.committed(2)

    def test_same_task_is_not_joined_twice(self):
        with patch.object(self.wave, "_perform", wraps=self.wave._perform) as perform:
            a, b = self.pair(second=self.claim("s0"))
            a.result(timeout=5)
            with self.assertRaises(RevisionConflictError):
                b.result(timeout=5)
        self.assertEqual(perform.call_count, 2)
        self.committed(1)

    def test_save_failure_releases_joined_waiters_without_success(self):
        self.saves.side_effect = OSError("interrupted")
        a, b = self.pair()
        for future in (a, b):
            with self.assertRaisesRegex(OSError, "interrupted"):
                future.result(timeout=5)
        self.assertEqual(self.saves.call_count, 1)
        self.assertIsNone(self.wave.store)
        self.committed(0)
