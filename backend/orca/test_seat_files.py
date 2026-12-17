import concurrent.futures
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import artifact_policy
import seat_files


class ArtifactExtensionPolicy(unittest.TestCase):
    def test_shared_preview_extensions_are_valid_attachments_and_unknown_types_fail_closed(self):
        self.assertTrue({"pdf", "png", "jpg", "jpeg", "md", "txt"} <= artifact_policy.ATTACHMENT_EXTENSIONS)
        self.assertTrue({"md", "txt", "json", "py", "patch"} <= artifact_policy.TEXT_PREVIEW_EXTENSIONS)
        self.assertTrue(artifact_policy.valid_attachment_name("summary.JSON"))
        self.assertTrue(artifact_policy.valid_attachment_name("report.PDF"))
        self.assertFalse(artifact_policy.valid_attachment_name("payload.zip"))
        self.assertFalse(artifact_policy.valid_attachment_name("../summary.json"))
        spec = {"step": "step-a", "path": "/tmp/artifact", "sha256": "a" * 64,
                "outputDigest": "b" * 64}
        seat_files.validate({"summary.json": spec})
        seat_files.validate({"summary.JSON": spec})
        with self.assertRaisesRegex(ValueError, "invalid attachment"):
            seat_files.validate({"payload.zip": spec})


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

    def test_soul_is_separate_scoped_and_explicitly_listed(self):
        memory = seat_files.read_curated_memory(self.config, "alpha", "bing.1")
        soul = seat_files.read_curated_memory(self.config, "alpha", "bing.1", "SOUL.md")
        self.assertNotEqual(memory["scope"], soul["scope"])
        memory_saved = seat_files.save_curated_memory(self.config, "alpha", "bing.1", "memory text",
                                                       memory["digest"], memory["scope"])
        soul_saved = seat_files.save_curated_memory(self.config, "alpha", "bing.1", "soul text",
                                                     soul["digest"], soul["scope"], "SOUL.md")
        self.assertEqual(seat_files.read_curated_memory(self.config, "alpha", "bing.1")["content"], "memory text")
        self.assertEqual(seat_files.read_curated_memory(self.config, "alpha", "bing.1", "SOUL.md")["content"], "soul text")
        self.assertEqual({row["sha256"] for row in seat_files.list_memories(self.config, "alpha")["items"]},
                         {memory_saved["digest"]})
        self.assertEqual({row["sha256"] for row in seat_files.list_curated(self.config, "alpha", document="SOUL.md")["items"]},
                         {soul_saved["digest"]})
        self.assertEqual(seat_files.read_curated_memory(self.config, "beta", "bing.1", "SOUL.md")["content"], "")
        self.assertEqual(seat_files.read_curated_memory(self.config, "alpha", "bing.2", "SOUL.md")["content"], "")
        with self.assertRaisesRegex(seat_files.MemoryConflict, "scope changed"):
            seat_files.save_curated_memory(self.config, "alpha", "bing.1", "wrong type",
                                            memory_saved["digest"], memory["scope"], "SOUL.md")

        blank = seat_files.read_curated_memory(self.config, "alpha", "bing.1", "SOUL.md")
        deleted = seat_files.save_curated_memory(self.config, "alpha", "bing.1", "", blank["digest"], blank["scope"], "SOUL.md")
        self.assertEqual(seat_files.read_curated_memory(self.config, "alpha", "bing.1", "SOUL.md")["content"], "")
        self.assertIn(soul_saved["digest"], {row["sha256"] for row in
            seat_files.list_curated(self.config, "alpha", {"bing.1": soul_saved["digest"]}, "SOUL.md")["items"]})
        self.assertEqual(len(deleted["digest"]), 64)

    def test_soul_enforces_document_allowlist_size_permissions_and_symlink_safety(self):
        with self.assertRaisesRegex(ValueError, "unknown curated document"):
            seat_files.read_curated_memory(self.config, "alpha", "bing.1", "../outside.md")
        current = seat_files.read_curated_memory(self.config, "alpha", "bing.1", "SOUL.md")
        with self.assertRaisesRegex(ValueError, "size"):
            seat_files.save_curated_memory(self.config, "alpha", "bing.1", "界" * 21846,
                                            current["digest"], current["scope"], "SOUL.md")
        directory, path = seat_files._curated_paths(self.config, "alpha", "bing.1", "SOUL.md")
        outside = self.root / "outside-soul.md"
        outside.write_text("do not read")
        path.symlink_to(outside)
        with self.assertRaises(OSError):
            seat_files.read_curated_memory(self.config, "alpha", "bing.1", "SOUL.md")
        path.unlink()
        current = seat_files.read_curated_memory(self.config, "alpha", "bing.1", "SOUL.md")
        saved = seat_files.save_curated_memory(self.config, "alpha", "bing.1", "private soul",
                                               current["digest"], current["scope"], "SOUL.md")
        _, path = seat_files._curated_paths(self.config, "alpha", "bing.1", "SOUL.md")
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            seat_files.read_curated_memory(self.config, "alpha", "bing.1", "SOUL.md")
        path.chmod(0o600)
        self.assertEqual(seat_files.read_memory(self.config, "alpha", "bing.1", saved["digest"], "SOUL.md"),
                         b"private soul")
        self.assertTrue(directory.is_dir())


if __name__ == "__main__":
    unittest.main()
