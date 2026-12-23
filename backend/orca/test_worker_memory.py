"""Linux child observations cannot grant unreserved memory or bypass pressure."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import elastic_schedule as es
import model_resources as mr
import worker_memory as memory


POLICY = dict(perSeat=8, reserveMiB=1024, workerMiB=192)


@contextmanager
def child():
    with subprocess.Popen([sys.executable, "-IS", "-c",
            "import sys; data=bytearray(16<<20);print('ok',flush=True);sys.stdin.buffer.read(1)"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        try:
            assert process.stdout.readline() == b"ok\n"
            yield process
        finally:
            process.communicate(b"x", timeout=5)


class ReservedMemory(unittest.TestCase):
    def test_headroom_credits_room_already_allocated_only_when_required(self):
        live = [dict(POLICY, reserveMiB=1152, _ticket="x")]
        with patch.object(memory, "resident_mib", return_value=100) as measure:
            with patch.object(es, "available_mib", return_value=2304):
                self.assertEqual(es._headroom(live, POLICY), 1984)
                measure.assert_not_called()
            with patch.object(es, "available_mib", return_value=1472):
                self.assertEqual(es._headroom(live, POLICY), 1252)
                measure.assert_called_once_with(live)
            with patch.object(es, "available_mib", side_effect=[1472, 0]):
                self.assertEqual(es._headroom(live, POLICY), 0)
            with patch.object(es, "available_mib", return_value=0):
                self.assertEqual(es._headroom(live, POLICY), 0)

    def test_actual_child_local_only_and_cleaned_when_lease_exits(self):
        if not Path("/proc/self/smaps_rollup").is_file():
            self.skipTest("requires Linux smaps_rollup")
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(es, "available_mib", return_value=8192))
        with child() as proc:
            client = SimpleNamespace(p=proc)
            route = es.Admission("pool", 8, es.resource_stamp(root), 1, "group", "a"*32)
            with es.reserve(root, mr, "a", route, POLICY) as reason:
                self.assertIsNone(reason)
                live = es._active(root/"elastic-capacity", mr)
                self.assertEqual(memory.resident_mib(live), 0)
                memory.attach(route, client)
                measured = memory.resident_mib(live)
                self.assertGreaterEqual(measured, 12)
                self.assertLessEqual(measured, 192)
                self.assertEqual(memory.resident_mib(live*2), measured)
                capped = [{**live[0], "workerMiB": 3}]
                self.assertEqual(memory.resident_mib(capped), 3)
                self.assertEqual(memory.resident_mib([dict(live[0], _ticket="not_mine")]), 0)
                with patch.object(es, "available_mib", return_value=1398):
                    with es.reserve(root, mr, "b", "another", POLICY) as admitted:
                        self.assertIsNone(admitted)
                    with patch.object(memory, "resident_mib", return_value=0), \
                         es.reserve(root, mr, "b", "another", POLICY) as blocked:
                        self.assertEqual(blocked, "memory_pressure")
            self.assertEqual(memory.resident_mib(live), 0)

    def test_only_verified_private_pages_excluding_files_lazyfree_and_shared(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        task = root / "450"
        task.mkdir()
        (task/"cgroup").write_bytes(b"0::/same")
        stats = f"450 (name ) with ) spaces) S {os.getpid()} " + "0 "*17 + "900 0"
        (task/"stat").write_text(stats)
        (task/"smaps_rollup").write_text(
            "Rss: 10240 kB\nAnonymous: 8192 kB\nPrivate_Dirty: 7168 kB\nLazyFree: 1024 kB\n")
        proc = SimpleNamespace(pid=450, poll=lambda: None)
        self.assertEqual(memory._private_mib(proc, b"0::/elsewhere", root), 0)
        self.assertEqual(memory._private_mib(proc, b"0::/same", root), 4)
        with patch.object(memory, "_identity", side_effect=[(900, b"a"), (901, b"a")]):
            self.assertEqual(memory._private_mib(proc, b"a", root), 0)
        proc.poll = lambda: 0
        self.assertEqual(memory._private_mib(proc, b"0::/same", root), 0)

    def test_anonymous_ticket_does_not_accept_a_pid_from_disk(self):
        self.assertEqual(memory.resident_mib([dict(POLICY, pid=os.getpid(), _ticket="unknown")]), 0)
        with patch.object(memory, "_private_mib", side_effect=PermissionError):
            memory.open_ticket("lease")
            try:
                with child() as process:
                    memory.attach(SimpleNamespace(ticket="lease"), SimpleNamespace(p=process))
                    self.assertEqual(memory.resident_mib([dict(POLICY, _ticket="lease")]), 0)
            finally:
                memory.close_ticket("lease")
