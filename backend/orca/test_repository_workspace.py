import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repository_workspace as workspace


class RepositoryWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.data = self.root / "data"
        self.data.mkdir(mode=0o700)
        self.git(self.source, "init", "-b", "main")
        self.git(self.source, "config", "user.name", "Workspace Fixture")
        self.git(self.source, "config", "user.email", "workspace@example.invalid")
        self.git(self.source, "remote", "add", "origin", "https://github.com/acme/ledger.git")
        (self.source / "README.md").write_text("workspace fixture\n", encoding="utf-8")
        self.git(self.source, "add", "README.md")
        self.git(self.source, "commit", "-m", "base")
        self.schedule_id = "a" * 64

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def git(path, *args, check=True):
        return subprocess.run(["git", "-C", str(path), *args], check=check,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_creates_private_independent_clone_and_reuses_it_without_overwrite(self):
        source_head = self.git(self.source, "rev-parse", "HEAD").stdout.decode().strip()
        created = workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id, now=10)
        target = Path(created["path"])
        self.assertTrue(created["enabled"])
        self.assertTrue(created["exists"])
        self.assertEqual(created["baseCommit"], source_head)
        self.assertEqual(created["head"], source_head)
        self.assertEqual(created["currentBranch"], "orca/schedule-" + self.schedule_id[:16])
        self.assertFalse(created["dirty"])
        self.assertEqual((target / "README.md").read_text(encoding="utf-8"), "workspace fixture\n")
        self.assertEqual(self.git(target, "remote", "get-url", "origin").stdout.decode().strip(),
                         "https://github.com/acme/ledger.git")
        self.assertEqual((target.parent.stat().st_mode & 0o777), 0o700)
        record = target.parent / "record.json"
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.git(self.source, "rev-parse", "HEAD").stdout.decode().strip(), source_head)

        (target / "README.md").write_text("user changes stay\n", encoding="utf-8")
        repeated = workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id, now=20)
        self.assertEqual(repeated["path"], str(target))
        self.assertTrue(repeated["dirty"])
        self.assertEqual((target / "README.md").read_text(encoding="utf-8"), "user changes stay\n")
        self.assertEqual(workspace.list_workspace(self.data, self.source, "acme/ledger", self.schedule_id)["path"],
                         str(target))

    def test_rejects_mismatched_remote_symlink_and_schedule_identity(self):
        with self.assertRaisesRegex(ValueError, "origin does not match"):
            workspace.inspect_source(self.source, "acme/other")
        link = self.root / "source-link"
        link.symlink_to(self.source, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "non-symlink"):
            workspace.inspect_source(link, "acme/ledger")
        with self.assertRaisesRegex(ValueError, "schedule ID"):
            workspace.create_workspace(self.data, self.source, "acme/ledger", "../escape")
        self.assertFalse((self.data / ".orca-repository-workspaces").exists())

    def test_unrecorded_existing_directory_is_preserved(self):
        manager = self.data / ".orca-repository-workspaces"
        manager.mkdir(mode=0o700)
        container = manager / self.schedule_id
        container.mkdir(mode=0o700)
        sentinel = container / "keep.txt"
        sentinel.write_text("do not overwrite", encoding="utf-8")
        with self.assertRaises(ValueError):
            workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "do not overwrite")

    def test_project_filter_commands_are_never_run_during_checkout(self):
        marker = self.root / "filter-ran"
        command = "sh -c 'touch " + str(marker) + "'"
        self.git(self.source, "config", "filter.sentinel.smudge", command)
        self.git(self.source, "config", "filter.sentinel.clean", "cat")
        (self.source / ".gitattributes").write_text("payload.txt filter=sentinel\n", encoding="utf-8")
        (self.source / "payload.txt").write_text("plain data\n", encoding="utf-8")
        self.git(self.source, "add", ".gitattributes", "payload.txt")
        self.git(self.source, "commit", "-m", "filter fixture")
        created = workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertFalse(marker.exists())
        self.assertEqual(created["phase"], "ready")
        self.assertEqual((Path(created["path"]) / "payload.txt").read_text(encoding="utf-8"), "plain data\n")

    def test_schedule_binding_requires_the_configured_repository(self):
        unavailable = workspace.workspace_for_schedule(self.data, None, None, self.schedule_id,
                                                       "acme/ledger", "list")
        self.assertFalse(unavailable["enabled"])
        self.assertIn("尚未配置", unavailable["state"])
        mismatch = workspace.workspace_for_schedule(self.data, self.source, "acme/other", self.schedule_id,
                                                    "acme/ledger", "create")
        self.assertFalse(mismatch["enabled"])
        self.assertIn("不匹配", mismatch["state"])
        self.assertFalse((self.data / ".orca-repository-workspaces").exists())


if __name__ == "__main__":
    unittest.main()
