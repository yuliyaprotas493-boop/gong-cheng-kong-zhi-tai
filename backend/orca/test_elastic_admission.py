"""Queued reservations retain separate kernel locks and live pressure checks."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

import elastic_admission
import elastic_schedule as es
import model_resources as mr
import worker_memory

POLICY = dict(perSeat=8, reserveMiB=1024, workerMiB=192, poolSlots={"pool": 8})


class _Queued:
    """Let all requests arrive before choosing a leader. No timing assumption."""
    def __init__(self, size):
        self.barrier = threading.Barrier(size, timeout=5)
        self.mutex = threading.Lock()

    def __enter__(self):
        self.barrier.wait()
        self.mutex.acquire()

    def __exit__(self, *args):
        self.mutex.release()


class Admissions(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = self.root / "elastic-capacity"
        self.group = elastic_admission.Group(self.root, mr)
        self.available = self.enterContext(patch.object(es, "available_mib", return_value=8192))
        self.tokens = []

    def route(self, limit=8):
        token = uuid4().hex
        self.tokens.append(token)
        return es.Admission("pool", limit, es.resource_stamp(self.root), 8, "goal", token)

    def tearDown(self):
        with mr.lock(self.directory / "allocate.lock"):
            self.assertEqual(es._active(self.directory, mr), [])
        for ticket in self.tokens:
            self.assertNotIn(ticket, worker_memory._children)

    def launch(self, size=8, *, policy=POLICY, limit=8):
        self.group._leases._leader = _Queued(size)
        wait = threading.Barrier(size, timeout=5)
        def execute(_):
            try:
                with es.reserve(self.root, mr, "a", self.route(limit), policy, group=self.group) as reason:
                    wait.wait()
                    return reason
            except OSError:
                return "failed"
        with ThreadPoolExecutor(max_workers=size) as pool:
            return list(pool.map(execute, range(size)))

    def test_one_directory_scan_one_lock_per_lane(self):
        with patch.object(es, "_active", wraps=es._active) as active, patch.object(
                es, "occupied", wraps=es.occupied) as occupied:
            self.assertEqual(self.launch(), [None]*8)
        self.assertEqual((active.call_count, occupied.call_count, self.available.call_count), (1, 1, 8))

    def test_no_hold_consumes_another_seat_or_pool_slot(self):
        for policy, blocked in [(dict(POLICY, perSeat=2), "seat_capacity"),
                                (dict(POLICY, poolSlots={"pool": 2}), "pool_reserved")]:
            self.assertCountEqual(self.launch(4, policy=policy), [None, None, blocked, blocked])

    def test_existing_nonelastic_occupant_counts_toward_limit(self):
        with mr.agent_capacity(self.root, "legacy", 4) as acquired:
            self.assertTrue(acquired)
            self.assertCountEqual(self.launch(4, limit=3), [None, None, "agent_capacity", "agent_capacity"])

    def test_each_lane_observes_pressure_and_quota(self):
        self.available.side_effect = [8192, 0, 8192, 8192]
        with patch.object(es, "pool_open", side_effect=[True, True, False]):
            self.assertCountEqual(self.launch(4), [None, "memory_pressure", None, "pool_unavailable"])

    def test_resource_generation_is_not_shared(self):
        valid = es.resource_stamp(self.root)
        with patch.object(es, "resource_stamp", side_effect=[valid]*4 + [valid, (), valid, ()]):
            self.assertCountEqual(self.launch(4), [None, None, "configuration_changed", "configuration_changed"])

    def test_failed_publication_unwinds_all_stacks(self):
        with patch.object(es, "pool_open", side_effect=[True, True, OSError("disk error")]):
            self.assertEqual(self.launch(4), ["failed"]*4)
        self.assertEqual(self.launch(3), [None]*3)

    def test_interrupted_lease_write_releases_bad_file_before_allocator_unlock(self):
        from contextlib import contextmanager
        before_unlock = []
        lock = mr.lock
        write = Path.write_text

        @contextmanager
        def inspect(path, *args, **kwargs):
            with lock(path, *args, **kwargs):
                try:
                    yield
                finally:
                    if path == self.directory / "allocate.lock":
                        before_unlock.append(es._active(self.directory, mr))

        def partial(path, text):
            write(path, "{")
            raise OSError("storage full")

        for group in (None, self.group):
            with (patch.object(Path, "write_text", partial), patch.object(mr, "lock", inspect),
                  self.assertRaisesRegex(OSError, "storage full")):
                with es.reserve(self.root, mr, "a", self.route(), POLICY, group=group):
                    self.fail("invalid lease admitted")
        self.assertEqual(before_unlock, [[], []])

    def test_cannot_borrow_a_group_from_another_resource_directory(self):
        with self.assertRaises(ValueError), es.reserve(
                self.root / "other", mr, "a", self.route(), POLICY, group=self.group):
            self.fail("unexpected admission")


class SlotAdmission(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.group = elastic_admission.Group(self.root, mr)
        self.pool = self.root / "pool.json"
        self.slots = self.pool.with_suffix(".slots")
        self.agents = self.root / "agent-capacity"

    def acquire(self, width, size, *, pool, observe=None, group=None):
        import pool_capacity
        group = group or self.group
        directory = self.slots if pool else self.agents
        group.slots(directory, width, pool)._leader = _Queued(size)
        acquired = threading.Barrier(size, timeout=5, action=observe)
        def execute(i):
            try:
                context = (pool_capacity.acquire(self.pool, width, group=group) if pool else
                           mr.agent_capacity(self.root, str(i), width, group=group))
                with context as ok:
                    acquired.wait()
                    return True if pool else ok
            except BlockingIOError:
                acquired.wait()
                return False
            except OSError:
                return "failed"
        with ThreadPoolExecutor(max_workers=size) as executor:
            return list(executor.map(execute, range(size)))

    def test_each_grant_has_a_different_slot_in_one_scan(self):
        import capacity_slots as slots
        def observe():
            with mr.lock(self.agents / ".allocate.lock"):
                self.assertEqual(slots.occupied(self.agents), 4)
        with patch.object(slots, "_open", wraps=slots._open) as probes:
            self.assertEqual(self.acquire(4, 8, pool=False, observe=observe).count(True), 4)
            self.assertEqual(probes.call_count, 100)  # One allocation, one observation.
        self.assertEqual(slots.occupied(self.agents), 0)

    def test_narrower_high_slot_protects_pool_during_bulk_borrow(self):
        import pool_capacity
        def observe():
            with self.assertRaises(BlockingIOError), pool_capacity.acquire(self.pool, 20):
                self.fail("pool overcommitted")
        with mr.lock(self.slots / "49"):
            (self.slots / "49").write_text("3")
            self.assertEqual(self.acquire(8, 8, pool=True, observe=observe).count(True), 2)
        self.assertEqual(self.acquire(8, 8, pool=True), [True]*8)

    def test_partial_write_cannot_leave_slots_after_the_failed_batch(self):
        import os
        from contextlib import ExitStack
        import pool_capacity
        write = os.pwrite
        count = 0
        def write_partial(fd, data, offset):
            nonlocal count
            count += 1
            return 0 if count == 3 else write(fd, data, offset)
        with patch.object(os, "pwrite", side_effect=write_partial):
            self.assertEqual(self.acquire(4, 4, pool=True), ["failed"]*4)
        with ExitStack() as stack:
            for _ in range(4):
                stack.enter_context(pool_capacity.acquire(self.pool, 4))

    def test_different_limits_and_directories_cannot_share_a_queue(self):
        first = self.group.slots(self.agents, 8, False)
        self.assertIs(first, self.group.slots(self.agents, 8, False))
        self.assertIsNot(first, self.group.slots(self.agents, 2, False))
        self.assertIsNot(first, self.group.slots(self.slots, 8, False))
        self.assertIsNot(first, self.group.slots(self.agents, 8, True))
