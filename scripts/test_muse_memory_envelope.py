"""Offline checks. Never apply hard limits to the test runner itself."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import resource
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from benchmark_muse_lanes import Meter
import elastic_host
from muse_memory_envelope import Envelope


class MemoryEnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.headroom = self.enterContext(patch.object(elastic_host, "available_mib", return_value=8192))
        self.limits = self.enterContext(patch.object(resource, "setrlimit"))
        self.existing = self.enterContext(patch.object(resource, "getrlimit", return_value=(-1, -1)))

    def test_limits_cover_host_and_all_children(self):
        for lanes, payload, mib in ((16, 256, 304), (32, 112, 160), (50, 64, 112)):
            budget = Envelope(lanes, payload, mib)
            self.assertLessEqual(budget.cap * budget.processes, 6144)
            self.assertGreaterEqual(budget.cap, payload + 48)
            self.limits.assert_called_with(resource.RLIMIT_AS, (budget.cap << 20,) * 2)

    def test_inherited_address_limit_never_raised(self):
        self.existing.return_value = (144 << 20, 160 << 20)
        self.assertEqual(Envelope(16, 4, 64).cap, 144)

    def test_oversize_and_low_headroom_do_not_set_limits(self):
        for args in ((16, 260, 310), (32, 80, 64), (50, 66, 120)):
            with self.assertRaises(ValueError):
                Envelope(*args)
        self.headroom.return_value = 3000
        with self.assertRaisesRegex(ValueError, "physical"):
            Envelope(16, 256, 304)
        self.limits.assert_not_called()

    def test_racing_last_launch_has_only_one_winner(self):
        budget = Envelope(4, 8, 64)
        meter = Meter()
        meter.children = [SimpleNamespace(poll=lambda: None) for _ in range(budget.processes - 2)]
        sync = threading.Barrier(4)
        def try_start(_):
            sync.wait(3)
            try:
                budget.reserve(meter)
            except RuntimeError as exc:
                self.assertEqual(str(exc), "offline child-process budget exceeded")
                started = False
            else:
                started = True
            finally:
                sync.wait(3)
            if started:
                budget.require_ticket()
                budget.release(meter, None)  # failed Popen also returns the ticket
            return started
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(try_start, range(4))), 1)
        self.assertEqual(budget.pending, 0)
        self.assertEqual(budget.max_seen, budget.processes)
        with self.assertRaises(RuntimeError):
            budget.require_ticket()
        with self.assertRaises(RuntimeError):
            budget.finish(meter)

    def test_peers_must_have_enforced_kernel_limits_and_resident_bytes(self):
        budget = Envelope(4, 8, 64)
        peer = SimpleNamespace(p=SimpleNamespace(pid=1))
        with patch.object(resource, "prlimit", return_value=(-1, -1)):
            with self.assertRaisesRegex(RuntimeError, "address-space"):
                budget.report([peer], 8)
        with patch.object(resource, "prlimit", return_value=(64 << 20,)*2), \
                patch.object(Path, "read_text", return_value="VmSize: 35670 kB\nRssAnon: 1 kB"):
            with self.assertRaisesRegex(RuntimeError, "not resident"):
                budget.report([peer], 8)

    def test_sampler_counts_departed_peers_but_propagates_permission_errors(self):
        meter = Meter()
        meter.children = [SimpleNamespace(pid=pid, returncode=None) for pid in (10, 11)]
        reads = ["VmRSS: 128 kB\nThreads: 2", FileNotFoundError(), ProcessLookupError()]
        with patch.object(Path, "read_text", side_effect=reads):
            self.assertEqual(meter.snapshot(), 128)
        self.assertEqual((meter.samples, meter.proc_read_misses, meter.peak_children), (1, 2, 0))
        with patch.object(Path, "read_text", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                meter.snapshot()

    def test_unregistered_subprocess_cannot_enter_meter(self):
        meter = Meter()
        meter.envelope = Envelope(4, 8, 64)
        with self.assertRaisesRegex(RuntimeError, "untracked"):
            meter.audit("subprocess.Popen", ["", []])

    def test_small_run_uses_hard_limits_only_in_disposable_tree(self):
        # The CLI re-execs itself in a clean environment.
        script = Path(__file__).with_name("benchmark_muse_lanes.py")
        proc = subprocess.run([sys.executable, str(script), "--bounded-8g", "--shared-pool",
                               "--lanes", "4", "--touch-mib", "12"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertGreaterEqual(data["procReadMisses"], 0)
        self.assertEqual(data["simultaneousPrompts"], 4)
        self.assertEqual(data["receipts"], 4)
        self.assertEqual(data["cooldownProbe"]["sent"], 0)
        evidence = data["envelope"]
        self.assertEqual(evidence["checkedHostAndPeers"], 5)
        self.assertGreaterEqual(evidence["peerAnonymousRssKiB"], 4 * 12 * 1024)
        self.assertLessEqual(evidence["processTreeAddressCeilingMiB"], 6144)
        self.assertLessEqual(evidence["maxConcurrentIncludingStarts"], evidence["processCap"])
        self.assertEqual(evidence["registeredStarts"], sum(data["spawns"].values()))
        self.limits.assert_not_called()


if __name__ == "__main__":
    unittest.main()
