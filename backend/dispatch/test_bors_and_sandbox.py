#!/usr/bin/env python3
"""Unit tests for bors_merge_queue.py and os_sandbox.py (Wave 2 / Step 4)."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bors_merge_queue as bors  # noqa: E402
import os_sandbox  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)
    return res.stdout.strip()


class TestBorsAndSandbox(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-b", "main")
        _git(self.repo, "config", "user.name", "Test")
        _git(self.repo, "config", "user.email", "test@local")
        (self.repo / "base.txt").write_text("base\n", encoding="utf-8")
        _git(self.repo, "add", "base.txt")
        _git(self.repo, "commit", "-m", "init")
        self.db = bors.open_queue_db(self.root / "queue.sqlite3")

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def _make_branch(self, name: str, filename: str, content: str) -> None:
        _git(self.repo, "checkout", "-b", name, "main")
        (self.repo / filename).write_text(content, encoding="utf-8")
        _git(self.repo, "add", filename)
        _git(self.repo, "commit", "-m", f"add {filename}")
        _git(self.repo, "checkout", "main")

    def test_batch_merge_healthy_branches(self) -> None:
        self._make_branch("feat-a", "a.txt", "ok-a\n")
        self._make_branch("feat-b", "b.txt", "ok-b\n")
        bors.enqueue_branch(self.db, branch="feat-a", seat="gongbu-1", task_id="T-1")
        bors.enqueue_branch(self.db, branch="feat-b", seat="gongbu-2", task_id="T-2")

        res = bors.process_next_batch(
            self.db,
            repo_dir=self.repo,
            main_branch="main",
            verify_fn=lambda wt: (True, "ok"),
            batch_size=4,
        )
        self.assertEqual(res, {"merged": ["feat-a", "feat-b"], "rejected": []})
        files_on_main = _git(self.repo, "ls-tree", "--name-only", "main").splitlines()
        self.assertIn("a.txt", files_on_main)
        self.assertIn("b.txt", files_on_main)

    def test_bisect_isolates_bad_branch_and_merges_good_ones(self) -> None:
        self._make_branch("good-1", "g1.txt", "good\n")
        self._make_branch("bad-2", "poison.txt", "POISON\n")
        self._make_branch("good-3", "g3.txt", "good\n")
        for b in ("good-1", "bad-2", "good-3"):
            bors.enqueue_branch(self.db, branch=b, seat="gongbu-1", task_id=b)

        def verifier(wt: Path) -> tuple[bool, str]:
            if (wt / "poison.txt").exists():
                return False, "poison_detected"
            return True, "ok"

        res = bors.process_next_batch(
            self.db, repo_dir=self.repo, main_branch="main", verify_fn=verifier, batch_size=4
        )
        self.assertEqual(res["merged"], ["good-1", "good-3"])
        self.assertEqual(res["rejected"], ["bad-2"])
        files_on_main = _git(self.repo, "ls-tree", "--name-only", "main").splitlines()
        self.assertIn("g1.txt", files_on_main)
        self.assertIn("g3.txt", files_on_main)
        self.assertNotIn("poison.txt", files_on_main)

    def test_merge_conflict_isolated_without_corrupting_main(self) -> None:
        self._make_branch("c-1", "base.txt", "version-1\n")
        self._make_branch("c-2", "base.txt", "version-2\n")
        bors.enqueue_branch(self.db, branch="c-1", seat="gongbu-1")
        bors.enqueue_branch(self.db, branch="c-2", seat="gongbu-2")

        res = bors.process_next_batch(
            self.db, repo_dir=self.repo, main_branch="main", verify_fn=lambda wt: (True, "ok"), batch_size=4
        )
        self.assertEqual(res["merged"], ["c-1"])
        self.assertEqual(res["rejected"], ["c-2"])
        wt_list = _git(self.repo, "worktree", "list")
        self.assertEqual(len(wt_list.splitlines()), 1)

    def test_sandbox_argv_builders_and_fail_closed_and_env_scrub(self) -> None:
        bwrap_cmd = os_sandbox.build_sandbox_argv(["python3", "-V"], worktree=self.repo, engine="bwrap")
        self.assertEqual(bwrap_cmd[0], "bwrap")
        self.assertIn("--unshare-net", bwrap_cmd)
        self.assertIn("--ro-bind-try", bwrap_cmd)
        # Host root must never be exposed read-only.
        self.assertNotIn(["--ro-bind", "/", "/"], [bwrap_cmd[i:i + 3] for i in range(len(bwrap_cmd) - 2)])

        mac_cmd = os_sandbox.build_sandbox_argv(["python3", "-V"], worktree=self.repo, engine="sandbox-exec")
        self.assertEqual(mac_cmd[0], "sandbox-exec")
        self.assertIn("(deny network*)", mac_cmd[2])
        self.assertIn("(allow file-write*", mac_cmd[2])

        with self.assertRaises(os_sandbox.SandboxUnavailableError):
            os_sandbox.run_in_sandbox(["python3", "-V"], worktree=self.repo, which_fn=lambda _: None)

        scrubbed = os_sandbox.scrub_env({
            "PATH": "/usr/bin",
            "VERIFIER_HMAC_KEY": "top-secret",
            "ANTHROPIC_API_KEY": "sk-ant-xxx",
        })
        self.assertEqual(scrubbed, {"PATH": "/usr/bin"})


    # --- Step 4 rework: branch-name injection, sandbox boundary, DB recovery ---

    def test_enqueue_rejects_illegal_branch_names(self) -> None:
        bad = [
            "--abort", "-x", "--upload-pack=touch", "", "  ", "HEAD",
            "refs/tags/v1", "refs/heads/", "a..b", "a//b", "/a", "a/",
            "a.lock", "feat.lock/x", ".hidden", "a/.hidden", "a b", "a~1",
            "a^", "a:b", "a?b", "a*b", "a[b", "a\\b", "a@{b}", "@", "a.",
            "a\tb", "a\nb",
        ]
        for name in bad:
            with self.subTest(branch=name):
                with self.assertRaises(bors.InvalidBranchError):
                    bors.enqueue_branch(self.db, branch=name, seat="gongbu-1")
        count = self.db.execute("SELECT COUNT(*) AS c FROM merge_queue").fetchone()["c"]
        self.assertEqual(count, 0)

    def test_branch_name_whitespace_rejected_not_stripped(self) -> None:
        # Raw input containing whitespace must be refused, never silently
        # stripped into a different branch the caller did not name.
        bad = [
            " feat-x", "feat-x ", " feat-x ", "\tfeat-x", "feat-x\n",
            " refs/heads/feat-x", "refs/heads/feat-x ", "feat\u00a0x",
        ]
        for name in bad:
            with self.subTest(branch=name):
                with self.assertRaises(bors.InvalidBranchError):
                    bors.validate_branch_name(name)
                with self.assertRaises(bors.InvalidBranchError):
                    bors.enqueue_branch(self.db, branch=name, seat="gongbu-1")
        count = self.db.execute("SELECT COUNT(*) AS c FROM merge_queue").fetchone()["c"]
        self.assertEqual(count, 0)
        # The clean name itself is still accepted unchanged.
        self.assertEqual(bors.validate_branch_name("feat-x"), "feat-x")
        self.assertEqual(bors.validate_branch_name("refs/heads/feat-x"), "feat-x")

    def test_enqueue_normalises_refs_heads_and_dedups(self) -> None:
        self._make_branch("feat-x", "x.txt", "x\n")
        eid1 = bors.enqueue_branch(self.db, branch="refs/heads/feat-x", seat="gongbu-1")
        eid2 = bors.enqueue_branch(self.db, branch="feat-x", seat="gongbu-2")
        self.assertEqual(eid1, eid2)
        row = self.db.execute("SELECT branch FROM merge_queue WHERE entry_id = ?", (eid1,)).fetchone()
        self.assertEqual(row["branch"], "feat-x")
        res = bors.process_next_batch(
            self.db, repo_dir=self.repo, verify_fn=lambda wt: (True, "ok"), batch_size=4
        )
        self.assertEqual(res, {"merged": ["feat-x"], "rejected": []})

    def test_processing_rejects_injected_row_and_merges_healthy(self) -> None:
        # Row written by another flow, bypassing enqueue validation.
        self._make_branch("good-z", "z.txt", "z\n")
        now = bors._utc_now()
        self.db.execute(
            "INSERT INTO merge_queue (entry_id, branch, seat, status, created_at_utc, updated_at_utc)"
            " VALUES ('badrow', '--abort', 'x', 'queued', ?, ?)",
            (now, now),
        )
        bors.enqueue_branch(self.db, branch="good-z", seat="gongbu-1")
        res = bors.process_next_batch(
            self.db, repo_dir=self.repo, verify_fn=lambda wt: (True, "ok"), batch_size=4
        )
        self.assertEqual(res["merged"], ["good-z"])
        self.assertEqual(res["rejected"], ["--abort"])
        row = self.db.execute("SELECT status, reason FROM merge_queue WHERE entry_id = 'badrow'").fetchone()
        self.assertEqual(row["status"], "rejected")
        self.assertIn("invalid_branch", row["reason"])
        self.assertIn("z.txt", _git(self.repo, "ls-tree", "--name-only", "main").splitlines())

    def test_ref_updated_db_failure_recovers_on_next_batch(self) -> None:
        self._make_branch("feat-r", "r.txt", "r\n")
        bors.enqueue_branch(self.db, branch="feat-r", seat="gongbu-1")
        real_update = bors._update_status

        def failing_update(*args: object, **kwargs: object) -> None:
            raise RuntimeError("db down")

        bors._update_status = failing_update  # type: ignore[assignment]
        try:
            with self.assertRaises(bors.RefUpdatedStatusPendingError):
                bors.process_next_batch(
                    self.db, repo_dir=self.repo, verify_fn=lambda wt: (True, "ok"), batch_size=4
                )
        finally:
            bors._update_status = real_update  # type: ignore[assignment]
        # Ref already advanced, status still testing: not lost, not re-merged.
        self.assertIn("r.txt", _git(self.repo, "ls-tree", "--name-only", "main").splitlines())
        row = self.db.execute("SELECT status FROM merge_queue WHERE branch = 'feat-r'").fetchone()
        self.assertEqual(row["status"], "testing")
        verify_calls: list[Path] = []

        def verifier(wt: Path) -> tuple[bool, str]:
            verify_calls.append(wt)
            return True, "ok"

        res = bors.process_next_batch(self.db, repo_dir=self.repo, verify_fn=verifier, batch_size=4)
        self.assertEqual(res, {"merged": ["feat-r"], "rejected": []})
        self.assertEqual(verify_calls, [])  # reconciled, not re-staged
        row = self.db.execute(
            "SELECT status, reason, merged_sha FROM merge_queue WHERE branch = 'feat-r'"
        ).fetchone()
        self.assertEqual(row["status"], "merged")
        self.assertEqual(row["reason"], "recovered_ref_already_on_main")
        self.assertEqual(row["merged_sha"], _git(self.repo, "rev-parse", "main"))

    def test_stale_testing_not_on_main_is_requeued_and_processed(self) -> None:
        self._make_branch("feat-s", "s.txt", "s\n")
        eid = bors.enqueue_branch(self.db, branch="feat-s", seat="gongbu-1")
        self.db.execute("UPDATE merge_queue SET status = 'testing' WHERE entry_id = ?", (eid,))
        res = bors.process_next_batch(
            self.db, repo_dir=self.repo, verify_fn=lambda wt: (True, "ok"), batch_size=4
        )
        self.assertEqual(res, {"merged": ["feat-s"], "rejected": []})
        self.assertIn("s.txt", _git(self.repo, "ls-tree", "--name-only", "main").splitlines())

    def test_sandbox_linux_boundary_argv(self) -> None:
        argv = os_sandbox.build_sandbox_argv(["python3", "-V"], worktree=self.repo, engine="bwrap")
        triples = [argv[i:i + 3] for i in range(len(argv) - 2)]
        self.assertNotIn(["--ro-bind", "/", "/"], triples)
        self.assertIn(["--ro-bind-try", "/usr", "/usr"], triples)
        self.assertIn(["--tmpfs", "/tmp"], [argv[i:i + 2] for i in range(len(argv) - 1)])
        self.assertIn("--unshare-pid", argv)
        # Worktree bind comes after tmpfs so a worktree under /tmp still works.
        self.assertGreater(argv.index(str(self.repo.resolve())), argv.index("--tmpfs"))
        with self.assertRaises(ValueError):
            os_sandbox.build_sandbox_argv(
                ["true"], worktree=self.repo, engine="bwrap", extra_read_paths=["/"]
            )
        with self.assertRaises(ValueError):
            os_sandbox.build_sandbox_argv(
                ["true"], worktree=self.repo, engine="bwrap", extra_read_paths=["relative/path"]
            )

    def test_sandbox_macos_profile_boundary_and_escaping(self) -> None:
        profile = os_sandbox.build_seatbelt_profile(self.repo)
        self.assertNotIn("(allow file-read*)\n", profile)  # no blanket read
        self.assertIn(f'(subpath "{self.repo.resolve().as_posix()}")', profile)
        self.assertIn('(subpath "/usr")', profile)
        self.assertNotIn('(subpath "/tmp")', profile)  # no shared-tmp write by default
        self.assertNotIn('(subpath "/private/tmp")', profile)
        self.assertIn("(deny network*)", profile)
        # Backslash + quote in a path must be escaped, not terminate the literal.
        tricky = self.root / 'a"b\\c'
        tricky.mkdir()
        escaped = os_sandbox.build_seatbelt_profile(tricky)
        self.assertIn('a\\"b\\\\c', escaped)
        # Control characters are refused outright.
        with self.assertRaises(ValueError):
            os_sandbox.build_seatbelt_profile(self.root / "bad\npath")
        with self.assertRaises(ValueError):
            os_sandbox.build_seatbelt_profile(self.repo, extra_read_paths=["/"])

    def test_sandbox_root_worktree_rejected_at_build_and_run(self) -> None:
        # A worktree resolving to "/" would expose the whole host fs
        # read-write; both build entry points and the run entry must refuse,
        # including spellings that only resolve to root.
        root_link = self.root / "root-link"
        root_link.symlink_to("/", target_is_directory=True)
        for wt in ("/", "/tmp/..", root_link):
            with self.subTest(worktree=str(wt)):
                with self.assertRaises(ValueError):
                    os_sandbox.build_sandbox_argv(["true"], worktree=wt, engine="bwrap")
                with self.assertRaises(ValueError):
                    os_sandbox.build_sandbox_argv(["true"], worktree=wt, engine="sandbox-exec")
                with self.assertRaises(ValueError):
                    os_sandbox.build_seatbelt_profile(wt)
                with self.assertRaises(ValueError):
                    os_sandbox.run_in_sandbox(["true"], worktree=wt)
                # Even the unsandboxed dev escape hatch must not run at root.
                with self.assertRaises(ValueError):
                    os_sandbox.run_in_sandbox(
                        ["true"], worktree=wt, allow_unsandboxed_dev=True,
                        which_fn=lambda _: None,
                    )
        # A normal worktree still builds fine.
        argv = os_sandbox.build_sandbox_argv(["true"], worktree=self.repo, engine="bwrap")
        self.assertIn(str(self.repo.resolve()), argv)

    def test_sandbox_bwrap_actually_blocks_host_read_and_outside_write(self) -> None:
        import shutil

        if not shutil.which("bwrap"):
            self.skipTest("bwrap not installed")
        # allow_network=True: some nested-sandbox hosts cannot create a net
        # namespace (bwrap then fails closed); the FS boundary is what this
        # test verifies, network denial is asserted on the argv above.
        probe = subprocess.run(
            os_sandbox.build_sandbox_argv(
                ["/usr/bin/true"], worktree=self.repo, engine="bwrap", allow_network=True
            ),
            capture_output=True, text=True, check=False,
        )
        if probe.returncode != 0:
            self.skipTest(f"bwrap unusable in this environment: {probe.stderr.strip()}")
        secret = self.root / "secret.txt"
        secret.write_text("TOPSECRET\n", encoding="utf-8")
        # /usr is bound read-only; a sibling of the worktree would land in the
        # isolated tmpfs /tmp instead of on the host, so it cannot prove this.
        outside = Path("/usr/bors-outside-test.txt")
        script = (
            "import pathlib, sys\n"
            f"try:\n    print(pathlib.Path({str(secret)!r}).read_text())\nexcept Exception as e:\n    print('read-blocked')\n"
            f"try:\n    pathlib.Path({str(outside)!r}).write_text('x')\n    print('write-allowed')\nexcept Exception:\n    print('write-blocked')\n"
            "pathlib.Path('inside.txt').write_text('ok')\n"
            "pathlib.Path('/tmp/scratch.txt').write_text('ok')\n"
            "print('inside-ok')\n"
        )
        res = os_sandbox.run_in_sandbox(
            ["python3", "-c", script], worktree=self.repo, timeout_s=30, allow_network=True
        )
        self.assertEqual(res["sandbox_mode"], "bwrap")
        self.assertEqual(res["returncode"], 0, res["stderr"])
        self.assertIn("read-blocked", res["stdout"])
        self.assertNotIn("TOPSECRET", res["stdout"])
        self.assertIn("write-blocked", res["stdout"])
        self.assertIn("inside-ok", res["stdout"])
        self.assertFalse(outside.exists())
        self.assertTrue((self.repo / "inside.txt").exists())


if __name__ == "__main__":
    unittest.main()
