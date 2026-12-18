import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repository_workspace as workspace


class RepositoryWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.old_umask = os.umask(0o077)  # 免疫宿主机 umask 007
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        # 0o700：inspect_source 要求属主可控目录（无 group/other 写位）。mkdir 的
        # mode 会被 umask 削位，先建再 chmod 才能真正确定权限，测试不受宿主机
        # umask（如 007 会造出 0770）影响。
        self.source.mkdir()
        os.chmod(self.source, 0o700)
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
        os.umask(self.old_umask)
        self.temp.cleanup()

    @staticmethod
    def git(path, *args, check=True):
        return subprocess.run(["git", "-C", str(path), *args], check=check,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def interrupt_creation(self, command):
        original = workspace._git

        def interrupted(cwd, *args, **kwargs):
            if args[:len(command)] == command:
                raise workspace.WorkspaceError("simulated checkout interruption")
            return original(cwd, *args, **kwargs)

        with patch.object(workspace, "_git", side_effect=interrupted):
            with self.assertRaisesRegex(ValueError, "simulated checkout interruption"):
                workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        return self.data / ".orca-repository-workspaces" / self.schedule_id / "workspace"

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

    def test_creation_sets_origin_head_if_clone_did_not_create_it(self):
        original = workspace._git

        def clone_without_origin_head(cwd, *args, **kwargs):
            result = original(cwd, *args, **kwargs)
            if args and args[0] == "clone":
                target = Path(args[-1])
                self.git(target, "symbolic-ref", "--delete",
                         "refs/remotes/origin/HEAD", check=False)
            return result

        with patch.object(workspace, "_git", side_effect=clone_without_origin_head):
            created = workspace.create_workspace(
                self.data, self.source, "acme/ledger", self.schedule_id)
        target = Path(created["path"])
        self.assertEqual(
            self.git(target, "symbolic-ref", "refs/remotes/origin/HEAD").stdout.decode().strip(),
            "refs/remotes/origin/main")

    def test_recovers_interrupted_checkout_and_repeated_recovery_is_idempotent(self):
        self.git(self.source, "tag", "v1")
        target = self.interrupt_creation(("restore",))
        self.assertFalse((target / "README.md").exists())
        record = workspace._read_record(target.parent)
        self.assertEqual(record["phase"], "creating")
        interrupted_status = self.git(target, "status", "--porcelain=v1").stdout.decode()
        self.assertIn("README.md", interrupted_status)

        recovered = workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertEqual(recovered["phase"], "ready")
        self.assertEqual(recovered["currentBranch"], "orca/schedule-" + self.schedule_id[:16])
        self.assertFalse(recovered["dirty"])
        self.assertEqual((target / "README.md").read_text(encoding="utf-8"), "workspace fixture\n")
        saved_record = (target.parent / "record.json").read_bytes()
        repeated = workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertEqual(repeated, recovered)
        self.assertEqual((target.parent / "record.json").read_bytes(), saved_record)

    def test_recovery_rejects_changed_source_and_preserves_interrupted_workspace(self):
        target = self.interrupt_creation(("restore",))
        record_before = (target.parent / "record.json").read_bytes()
        status_before = self.git(target, "status", "--porcelain=v1", "-z").stdout
        (self.source / "later.txt").write_text("new source version\n", encoding="utf-8")
        self.git(self.source, "add", "later.txt")
        self.git(self.source, "commit", "-m", "source advanced")

        with self.assertRaisesRegex(ValueError, "baseline"):
            workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertEqual((target.parent / "record.json").read_bytes(), record_before)
        self.assertEqual(self.git(target, "status", "--porcelain=v1", "-z").stdout, status_before)
        self.assertFalse((target / "README.md").exists())

    def test_recovery_rejects_tampering_and_preserves_user_content(self):
        target = self.interrupt_creation(("restore",))
        sentinel = target / "README.md"
        sentinel.write_text("user content to preserve\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changes or extra files"):
            workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "user content to preserve\n")
        self.assertEqual(workspace._read_record(target.parent)["phase"], "creating")

    def test_recovery_rejects_git_config_symlink_before_using_it(self):
        target = self.interrupt_creation(("restore",))
        config = target / ".git" / "config"
        external = self.root / "external-git-config"
        external.write_text("[core]\n\tfsmonitor = touch " + str(self.root / "unexpected-marker") + "\n",
                            encoding="utf-8")
        config.unlink()
        config.symlink_to(external)

        with self.assertRaisesRegex(ValueError, "metadata is unsafe"):
            workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertFalse((self.root / "unexpected-marker").exists())
        self.assertTrue(external.is_file())

    def test_recovery_rejects_git_head_symlink_without_touching_external_file(self):
        target = self.interrupt_creation(("restore",))
        head = target / ".git" / "HEAD"
        external = self.root / "external-head"
        external.write_text("ref: refs/heads/main\n", encoding="utf-8")
        head.unlink()
        head.symlink_to(external)

        with self.assertRaisesRegex(ValueError, "Git metadata is unsafe"):
            workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertEqual(external.read_text(encoding="utf-8"), "ref: refs/heads/main\n")

    def test_recovery_rejects_unexpected_git_configuration_and_refs(self):
        target = self.interrupt_creation(("restore",))
        self.git(target, "config", "--local", "core.ignorecase", "true")
        with self.assertRaisesRegex(ValueError, "unexpected keys"):
            workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.git(target, "config", "--local", "--unset", "core.ignorecase")
        base = self.git(target, "rev-parse", "HEAD").stdout.decode().strip()
        self.git(target, "update-ref", "refs/heads/unexpected", base)
        with self.assertRaisesRegex(ValueError, "references differ"):
            workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertEqual(self.git(target, "rev-parse", "refs/heads/unexpected").stdout.decode().strip(), base)

    def test_recovery_rejects_skip_worktree_index_flags(self):
        target = self.interrupt_creation(("restore",))
        self.git(target, "update-index", "--skip-worktree", "README.md")
        with self.assertRaisesRegex(ValueError, "hidden or assumed-unchanged"):
            workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)

    def test_recovery_does_not_change_permissions_when_rejecting_unsafe_workspace(self):
        target = self.interrupt_creation(("restore",))
        target.chmod(0o777)
        with self.assertRaisesRegex(ValueError, "owner-controlled directory"):
            workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertEqual(target.stat().st_mode & 0o777, 0o777)

    def test_recovery_on_ready_workspace_never_overwrites_user_changes(self):
        created = workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        target = Path(created["path"])
        (target / "README.md").write_text("later user work\n", encoding="utf-8")
        recovered = workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertTrue(recovered["dirty"])
        self.assertEqual((target / "README.md").read_text(encoding="utf-8"), "later user work\n")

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

    def test_rejects_highly_compressed_checkout_before_workspace_creation(self):
        payload = self.source / "large-repeat.txt"
        payload.write_bytes(b"A" * (256 * 1024))
        self.git(self.source, "add", "large-repeat.txt")
        self.git(self.source, "commit", "-m", "large expanded blob")
        source = workspace.inspect_source(self.source, "acme/ledger")
        self.assertLess(source["objectStoreBytes"], payload.stat().st_size)

        with patch.object(workspace, "MAX_CHECKOUT_ALLOCATION_BYTES", 128 * 1024):
            with self.assertRaisesRegex(ValueError, "expanded checkout"):
                workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        container = self.data / ".orca-repository-workspaces" / self.schedule_id
        self.assertFalse(container.exists())

    def test_recovery_rechecks_checkout_budget_before_restoring_files(self):
        payload = self.source / "large-repeat.txt"
        payload.write_bytes(b"B" * (256 * 1024))
        self.git(self.source, "add", "large-repeat.txt")
        self.git(self.source, "commit", "-m", "large expanded blob")
        with patch.object(workspace, "MAX_CHECKOUT_ALLOCATION_BYTES", 1024 * 1024):
            target = self.interrupt_creation(("restore",))
        record_before = (target.parent / "record.json").read_bytes()
        self.assertFalse((target / "large-repeat.txt").exists())

        with patch.object(workspace, "MAX_CHECKOUT_ALLOCATION_BYTES", 128 * 1024):
            with self.assertRaisesRegex(ValueError, "expanded checkout"):
                workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertFalse((target / "large-repeat.txt").exists())
        self.assertEqual((target.parent / "record.json").read_bytes(), record_before)
        self.assertEqual(workspace._read_record(target.parent)["phase"], "creating")

    def test_rejects_too_many_checkout_files_and_directories_before_creation(self):
        for index in range(4):
            path = self.source / ("nested-" + str(index)) / "payload.txt"
            path.parent.mkdir()
            path.write_text("x", encoding="utf-8")
        self.git(self.source, "add", ".")
        self.git(self.source, "commit", "-m", "many checkout entries")

        with patch.object(workspace, "MAX_WORKSPACE_ENTRIES", 5):
            with self.assertRaisesRegex(ValueError, "file/directory count"):
                workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        container = self.data / ".orca-repository-workspaces" / self.schedule_id
        self.assertFalse(container.exists())

    def test_insufficient_disk_space_or_inodes_fail_before_clone(self):
        container = self.data / ".orca-repository-workspaces" / self.schedule_id
        with patch.object(workspace, "_filesystem_capacity", return_value=(0, 10**9, 4096)):
            with self.assertRaisesRegex(ValueError, "insufficient free disk space"):
                workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertFalse(container.exists())

        with patch.object(workspace, "_filesystem_capacity", return_value=(10**12, 1024, 4096)):
            with self.assertRaisesRegex(ValueError, "insufficient free inodes"):
                workspace.create_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertFalse(container.exists())

    def test_interrupted_recovery_rechecks_free_disk_before_restoring_files(self):
        with patch.object(workspace, "_filesystem_capacity", return_value=(10**12, 10**9, 4096)):
            target = self.interrupt_creation(("restore",))
        record_before = (target.parent / "record.json").read_bytes()
        self.assertFalse((target / "README.md").exists())

        with patch.object(workspace, "_filesystem_capacity", return_value=(0, 10**9, 4096)):
            with self.assertRaisesRegex(ValueError, "insufficient free disk space"):
                workspace.recover_workspace(self.data, self.source, "acme/ledger", self.schedule_id)
        self.assertFalse((target / "README.md").exists())
        self.assertEqual((target.parent / "record.json").read_bytes(), record_before)
        self.assertEqual(workspace._read_record(target.parent)["phase"], "creating")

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
