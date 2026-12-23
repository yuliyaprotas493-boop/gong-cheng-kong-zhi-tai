"""Local slot accounting must interoperate with old-style flock holders."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import capacity_slots
from durable_files import lock
import model_resources as mr
import pool_capacity


class SlotTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.agents = self.root / "agent-capacity"
        self.pool = self.root / "pool.json"
        self.slots = self.pool.with_suffix(".slots")

    def test_sparse_namespace_only_creates_new_candidate(self):
        with mr.agent_capacity(self.root, "worker", 50) as first:
            self.assertTrue(first)
            self.assertEqual(capacity_slots.occupied(self.agents), 1)
            with self.assertRaises(BlockingIOError), lock(self.agents / "slot-0.lock", True):
                pass
            with mr.agent_capacity(self.root, "worker", 50) as duplicate:
                self.assertFalse(duplicate)
        self.assertEqual(capacity_slots.occupied(self.agents), 0)
        self.assertEqual([p.name for p in self.agents.glob("slot-*.lock")], ["slot-0.lock"])

    def test_active_old_slots_above_new_width_count_and_release(self):
        with lock(self.agents / "slot-49.lock", True):
            with mr.agent_capacity(self.root, "a", 1) as allowed:
                self.assertFalse(allowed)
                self.assertEqual(capacity_slots.occupied(self.agents), 1)
                with lock(self.agents / "slot-0.lock", True):
                    pass
            with mr.agent_capacity(self.root, "b", 2) as allowed:
                self.assertTrue(allowed)
                self.assertEqual(capacity_slots.occupied(self.agents), 2)
        self.assertEqual(capacity_slots.occupied(self.agents), 0)

    def test_busy_pool_wins_across_different_widths_and_holes(self):
        # A legacy shared-pool holder used a higher index before contraction.
        with lock(self.slots / "49", True):
            (self.slots / "49").write_text("2")
            with pool_capacity.acquire(self.pool, 50):
                self.assertEqual((self.slots / "0").read_text(), "50")
                with self.assertRaises(BlockingIOError), pool_capacity.acquire(self.pool, 50):
                    pass
        with pool_capacity.acquire(self.pool, 2):
            self.assertEqual((self.slots / "0").read_text(), "2")
            with pool_capacity.acquire(self.pool, 2):
                with self.assertRaises(BlockingIOError), pool_capacity.acquire(self.pool, 3):
                    pass

    def test_malformed_live_width_fails_without_leaking_candidate(self):
        for value in ("", "NaN", "0", "99", "500", "2" * 10000):
            with lock(self.slots / "17", True):
                (self.slots / "17").write_text(value)
                with self.assertRaises(ValueError), pool_capacity.acquire(self.pool, 3):
                    pass
                with lock(self.slots / "0", True):
                    pass
        with pool_capacity.acquire(self.pool, 3):
            self.assertEqual((self.slots / "0").read_text(), "3")

    def test_short_write_aborts_and_releases(self):
        with patch.object(os, "pwrite", return_value=1):
            with self.assertRaises(OSError), pool_capacity.acquire(self.pool, 20):
                pass
        with pool_capacity.acquire(self.pool, 2):
            self.assertEqual((self.slots / "0").read_text(), "2")

    def test_never_follow_or_truncate_linked_files(self):
        target = self.root / "unrelated"
        target.write_text("private")
        self.slots.mkdir()
        link = self.slots / "0"
        link.symlink_to(target)
        with self.assertRaises(OSError), pool_capacity.acquire(self.pool, 2):
            pass
        link.unlink()
        os.link(target, link)
        with self.assertRaises(ValueError), pool_capacity.acquire(self.pool, 2):
            pass
        self.assertEqual(target.read_text(), "private")

    def test_evidence_survives_worker_exit_but_no_live_slot_remains(self):
        code = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
os.write(fd, b'1')
print('locked', flush=True)
sys.stdin.readline()
os._exit(0)
"""
        self.slots.mkdir()
        with subprocess.Popen([sys.executable, "-IS", "-c", code, str(self.slots / "49")],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as peer:
            try:
                self.assertEqual(peer.stdout.readline(), b"locked\n")
                with self.assertRaises(BlockingIOError), pool_capacity.acquire(self.pool, 2):
                    pass
            finally:
                peer.stdin.close()
                peer.wait(timeout=4)
        with pool_capacity.acquire(self.pool, 2), pool_capacity.acquire(self.pool, 2):
            self.assertEqual((self.slots / "49").read_text(), "1")

    def test_full_namespace_keeps_exact_limit_across_non_fifo_release(self):
        contexts = []
        with ExitStack() as stack:
            for _ in range(50):
                held = stack.enter_context(ExitStack())
                held.enter_context(pool_capacity.acquire(self.pool, 50))
                contexts.append(held)
            with self.assertRaises(BlockingIOError), pool_capacity.acquire(self.pool, 50):
                pass
            contexts[20].close()
            with pool_capacity.acquire(self.pool, 50):
                with self.assertRaises(BlockingIOError), pool_capacity.acquire(self.pool, 50):
                    pass
        with pool_capacity.acquire(self.pool):
            pass
