from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
import unittest

from check_field_handoff import inspect


class Inventory(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q", "-b", "fixture")
        self.git("commit", "--allow-empty", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")

    def git(self, *args):
        return check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                             "-c", "commit.gpgsign=false", *args], cwd=self.root, text=True).strip()

    def check(self, head, prefix="fixtures/"):
        return inspect(self.root, "fixture", self.base, head, prefix)["state"]

    def test_identity_and_paths(self):
        self.assertEqual(inspect(self.root, "missing", self.base, self.base, None)["state"], "missing")
        self.assertEqual(self.check(self.base), "empty")
        (self.root/"fixtures").mkdir()
        (self.root/"fixtures/a b").write_text("sample")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        tip = self.git("rev-parse", "HEAD")[:7]
        self.assertEqual(self.check(self.base), "unexpected_head")
        self.assertEqual(self.check(tip), "review_required")
        self.assertEqual(self.check(tip, "docs/"), "out_of_scope")
        self.git("update-ref", "refs/remotes/origin/fixture", self.base)
        self.assertEqual(self.check(tip), "diverged")

    def test_pinned_delivery_needs_a_live_ref_and_matching_base(self):
        self.git("commit", "--allow-empty", "-qm", "empty")
        tip = self.git("rev-parse", "HEAD")[:7]
        self.assertEqual(inspect(self.root, None, self.base, tip, None)["state"], "empty")
        (self.root/"sample").write_text("sample")
        self.git("add", ".")
        self.git("commit", "-qm", "sample")
        self.assertEqual(inspect(self.root, None, self.base, tip, None)["state"], "missing")
        current = self.git("rev-parse", "HEAD")[:7]
        row = inspect(self.root, None, self.base, current, None)
        self.assertEqual(row["state"], "review_required")
        self.assertEqual(row["refs"], ["refs/heads/fixture"])

    def test_pack_preserves_source_refs_and_excludes_other_work(self):
        from pack_field_delivery import pack
        (self.root/"sample").write_text("sample")
        self.git("add", ".")
        self.git("commit", "-qm", "sample")
        pin = self.git("rev-parse", "HEAD")[:7]
        self.git("commit", "--allow-empty", "-qm", "later")
        before = self.git("show-ref")
        output = self.root/"delivery.bundle"
        pack(self.root, output, {"field/05": pin}, {"field/05": self.base})
        self.assertEqual(self.git("show-ref"), before)
        self.assertEqual(self.git("bundle", "list-heads", str(output)),
                         self.git("rev-parse", pin) + " refs/heads/field/05")
        with self.assertRaises(FileExistsError):
            pack(self.root, output, {"field/05": pin}, {"field/05": self.base})

    def test_unrelated(self):
        self.git("commit", "--allow-empty", "-qm", "later")
        later = self.git("rev-parse", "HEAD")
        self.assertEqual(inspect(self.root, "fixture", later, self.base, None)["state"], "unexpected_head")
        self.git("branch", "earlier", self.base)
        self.assertEqual(inspect(self.root, "earlier", later, self.base, None)["state"], "wrong_base")


if __name__ == "__main__":
    unittest.main()
