import concurrent.futures
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import seat_files


class CuratedMemory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = {"db": str(self.root / "ledger.sqlite"), "dataDir": str(self.root)}

    def test_persists_and_is_scoped_by_channel_and_seat(self):
        missing = seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        self.assertEqual((missing["content"], missing["digest"]), ("", ""))
        saved = seat_files.save_curated_memory(self.config, "alpha", "bing.1", "# Notes\nKeep context.",
                                               missing["digest"], missing["scope"])
        self.assertTrue(saved["changed"])
        self.assertEqual(saved["bytes"], len("# Notes\nKeep context.".encode()))

        # A fresh call with reconstructed config reads the durable file, not process memory.
        restarted = seat_files.read_curated_memory(dict(self.config), "alpha", "bing.1")
        self.assertEqual(restarted["content"], "# Notes\nKeep context.")
        self.assertEqual(restarted["digest"], saved["digest"])
        self.assertEqual(seat_files.read_curated_memory(self.config, "alpha", "bing.2")["content"], "")
        self.assertEqual(seat_files.read_curated_memory(self.config, "beta", "bing.1")["content"], "")
        listed = seat_files.list_memories(self.config, "alpha")
        self.assertIn(saved["digest"], {item["sha256"] for item in listed["items"]})

    def test_scope_token_prevents_stale_editor_cross_channel_or_seat_write(self):
        source = seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        other_channel = seat_files.read_curated_memory(self.config, "beta", "bing.1")
        other_seat = seat_files.read_curated_memory(self.config, "alpha", "bing.2")
        for channel, seat in (("beta", "bing.1"), ("alpha", "bing.2")):
            with self.assertRaisesRegex(seat_files.MemoryConflict, "scope changed"):
                seat_files.save_curated_memory(self.config, channel, seat, "private old text",
                                               source["digest"], source["scope"])
        self.assertEqual(other_channel["content"], "")
        self.assertEqual(other_seat["content"], "")

    def test_stale_revision_and_oversize_are_rejected_without_overwrite(self):
        first = seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        saved = seat_files.save_curated_memory(self.config, "alpha", "bing.1", "version one",
                                               first["digest"], first["scope"])
        with self.assertRaisesRegex(ValueError, "changed"):
            seat_files.save_curated_memory(self.config, "alpha", "bing.1", "stale overwrite",
                                           first["digest"], first["scope"])
        with self.assertRaisesRegex(ValueError, "size"):
            seat_files.save_curated_memory(self.config, "alpha", "bing.1", "界" * 21846,
                                           saved["digest"], first["scope"])
        current = seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        self.assertEqual(current["content"], "version one")

    def test_concurrent_writers_cannot_silently_overwrite(self):
        current = seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        barrier = threading.Barrier(2)

        def write(text):
            barrier.wait(timeout=3)
            try:
                seat_files.save_curated_memory(self.config, "alpha", "bing.1", text,
                                               current["digest"], current["scope"])
                return "saved"
            except ValueError as exc:
                if "changed" in str(exc):
                    return "stale"
                raise

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, ("writer A", "writer B")))
        self.assertCountEqual(results, ["saved", "stale"])
        current = seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        self.assertIn(current["content"], ("writer A", "writer B"))

    def test_private_file_and_atomic_replace_failure(self):
        current = seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        saved = seat_files.save_curated_memory(self.config, "alpha", "bing.1", "durable value",
                                               current["digest"], current["scope"])
        directory, path = seat_files._curated_paths(self.config, "alpha", "bing.1")

        with patch.object(seat_files.os, "replace", side_effect=OSError("simulated replace failure")):
            with self.assertRaisesRegex(OSError, "simulated"):
                seat_files.save_curated_memory(self.config, "alpha", "bing.1", "uncommitted value",
                                               saved["digest"], current["scope"])
        self.assertEqual(seat_files.read_curated_memory(self.config, "alpha", "bing.1")["content"], "durable value")
        self.assertFalse(list(directory.glob(".MEMORY.md-*")))

        path.chmod(0o644)
        with self.assertRaises(ValueError):
            seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        path.chmod(0o600)
        outside = self.root / "outside.md"
        outside.write_text("outside")
        path.unlink()
        path.symlink_to(outside)
        with self.assertRaises(OSError):
            seat_files.read_curated_memory(self.config, "alpha", "bing.1")


if __name__ == "__main__":
    unittest.main()
