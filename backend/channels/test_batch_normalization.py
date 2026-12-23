"""Bounded single-worker wire reuse cannot stand in for authorization."""
import os
from pathlib import Path
import select
import shutil
import tempfile
import unittest
from unittest.mock import patch

from channel_tasks_judge import _batch_check as batch

CORE = Path(__file__).resolve().parents[1] / "core-rust/target/release/console-core"


class WireReuse(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(select, "poll"), "requires pollable pipes")
        self.enterContext(patch.dict(os.environ, CONSOLE_CORE_STREAM="1", CONSOLE_CORE_BIN="",
                                    BATCH_RUST_CHECK=""))
        self.stream = batch._BatchStream()
        self.addCleanup(self.stream.close)

    def request(self, kind="validate_bindings", binary=CORE, **extra):
        case = {"kind": kind, "bindings": [], **extra}
        return self.stream.request(binary, [("org", case)], {"ValueError"}, 2)[0]

    def test_same_wire_new_value_object_and_no_authority_reuse(self):
        first = self.request()
        self.assertIs(first["value"], True)
        first["value"] = False
        self.assertIs(self.request()["value"], True)
        self.assertEqual(self.stream.sequence, 1)
        for _ in range(2):
            self.request("permits", seat="bing.1", action="research", author=None)
        self.assertEqual(self.stream.sequence, 3)
        self.request(comment=True)
        self.request(comment=1)
        self.assertEqual(self.stream.sequence, 5)
        for kind in ("spend", "goal-contract", "channel-task", "quota-evidence"):
            self.assertFalse(batch._reusable([(kind, {"kind":"reconcile"})], b"{}"))

    def test_size_fifo_and_no_loss_of_stream_failure(self):
        for i in range(80):
            self.request(comment=i)
        self.assertEqual(len(self.stream.normalized), 64)
        self.request(comment=0)
        self.assertEqual(self.stream.sequence, 81)
        for _ in range(2):
            self.request(comment="x"*8193)
        self.assertEqual(self.stream.sequence, 83)
        self.stream.proc.kill()
        self.stream.proc.wait()
        with self.assertRaises(batch.BatchUnavailable):
            self.request(comment=0)
        self.assertFalse(self.stream.normalized)
        self.assertIsNone(self.stream.proc)

    def test_replacement_and_close_reset_reuse(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        original, new = folder / "core", folder / "next"
        shutil.copy(CORE, original)
        self.request(binary=original)
        self.request(binary=original, comment=1)
        old = self.stream.proc
        shutil.copy(CORE, new)
        new.replace(original)
        self.request(binary=original)
        self.assertIsNotNone(old.returncode)
        self.assertEqual(self.stream.sequence, 1)
        self.assertEqual(len(self.stream.normalized), 1)
        self.stream.close()
        self.assertFalse(self.stream.normalized)
