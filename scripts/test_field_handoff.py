from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory
import unittest

from check_field_handoff import BRANCHES, bundle_cover, in_scope, inspect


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
        tip = self.git("rev-parse", "HEAD")
        self.assertEqual(self.check(self.base), "unexpected_head")
        self.assertEqual(self.check(tip), "review_required")
        self.assertEqual(self.check(tip, "docs/"), "out_of_scope")
        self.git("update-ref", "refs/remotes/origin/fixture", self.base)
        self.assertEqual(self.check(tip), "diverged")

    def test_only_canonical_and_declared_producer_aliases_count(self):
        # The same commit is available locally on fixture, not on field/05 yet.
        name = "field/05-multiturn"
        self.assertEqual(inspect(self.root, name, self.base, self.base, "fixtures/")["state"], "missing")
        self.git("branch", "field/05", self.base)
        self.assertEqual(inspect(self.root, name, self.base, self.base, "fixtures/")["state"], "empty")
        self.git("commit", "--allow-empty", "-qm", "later")
        self.git("branch", name, "HEAD")
        self.assertEqual(inspect(self.root, name, self.base, self.base, "fixtures/")["state"], "diverged")

    def test_only_full_object_pins_can_identify_base_and_tip(self):
        for base, head in ((self.base, self.base[:7]), (self.base[:7], self.base),
                           (self.base, self.base.upper()), (self.base, "HEAD")):
            self.assertEqual(inspect(self.root, "fixture", base, head, "fixtures/")["state"], "invalid_pin")

    def test_scope_checks_canonical_repository_paths(self):
        self.assertTrue(in_scope("docs/field/审查.md", "docs/field/"))
        for path in ("docs/field2/x", "docs/field/../x", "docs/field/./x", "docs/field//x",
                     "/docs/field/x", "docs/field/child\\x"):
            self.assertFalse(in_scope(path, "docs/field/"), path)
        for prefix in (None, "", "/", "docs/field", "docs/../", "docs//"):
            self.assertFalse(in_scope("docs/field/x", prefix), prefix)

    def test_shallow_history_is_not_evidence_of_wrong_base(self):
        self.git("commit", "--allow-empty", "-qm", "middle")
        self.git("commit", "--allow-empty", "-qm", "last")
        tip = self.git("rev-parse", "HEAD")
        with TemporaryDirectory() as tmp:
            self.git("clone", "-q", "--depth=1", "--single-branch", self.root.as_uri(), tmp)
            self.assertEqual(inspect(tmp, "fixture", self.base, tip, "fixtures/")["state"], "missing_base")
            # Fetch the base alone; the intermediate commit remains unavailable.
            check_output(["git", "fetch", "-q", "--depth=1", "origin", self.base], cwd=tmp)
            self.assertEqual(inspect(tmp, "fixture", self.base, tip, "fixtures/")["state"], "ancestry_unverified")

    def test_actual_bundle_cover_checks_unknown_and_mismatched_heads_separately(self):
        specs = [(name, self.base, self.base, scope) for name, _, _, scope in BRANCHES]
        names = [name for name, _, _, _ in specs]
        for name in names:
            self.git("branch", name, self.base)
        def cover(label, refs):
            path = self.root / (label + ".bundle")
            self.git("bundle", "create", str(path), *["refs/heads/" + r for r in refs])
            return bundle_cover(self.root, path, specs)
        valid = cover("valid", names)
        self.assertEqual((valid["state"], valid["declared"]), ("cover_verified", 15))
        unknown = cover("extra", [*names, "fixture"])
        self.assertEqual((unknown["state"], unknown["unexpected"], unknown["missing"]),
                         ("cover_not_verified", ["refs/heads/fixture"], []))
        self.git("branch", "field/05", self.base)
        self.assertEqual(cover("legacy", [*names, "field/05"])["duplicate"], ["field/05-multiturn"])
        self.git("commit", "--allow-empty", "-qm", "changed")
        self.git("branch", "-f", names[0], "HEAD")
        wrong = cover("changed", names[:-1])
        self.assertEqual((wrong["wrong_head"], wrong["missing"]), ([names[0]], [names[-1]]))
        self.assertEqual(wrong["state"], "cover_not_verified")

    def test_unreadable_bundle_never_claims_all_stations_missing(self):
        damaged = self.root / "invalid.bundle"
        damaged.write_bytes(b"unreadable delivery")
        self.assertEqual(bundle_cover(self.root, damaged), {"state": "invalid_bundle"})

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

    def test_registered_station_boundaries_are_pinned(self):
        # Even branches discovered by object ID have a path contract.
        self.assertEqual(len(BRANCHES), 15)
        self.assertEqual(len({pin for _, _, pin, _ in BRANCHES}), 15)
        for branch, base, pin, prefix in BRANCHES:
            self.assertTrue(branch)
            self.assertRegex(base, r"^[0-9a-f]{40}$")
            self.assertRegex(pin, r"^[0-9a-f]{40}$")
            self.assertTrue(prefix and prefix.endswith("/"))
        self.assertEqual(len({prefix for _, _, _, prefix in BRANCHES}), 15)

    def test_missing_base_reported_for_a_present_delivery(self):
        self.assertEqual(inspect(self.root, "fixture", "0" * 40, self.base,
                                 "fixtures/")["state"], "missing_base")

    def test_right_commit_wrong_directory_cannot_enter_review(self):
        (self.root/"outside").write_text("sample")
        self.git("add", "outside")
        self.git("commit", "-qm", "sample")
        current = self.git("rev-parse", "HEAD")
        self.assertEqual(inspect(self.root, "fixture", self.base, current,
                                 "fixtures/field/multiturn/")["state"], "out_of_scope")

    def test_unrelated(self):
        self.git("commit", "--allow-empty", "-qm", "later")
        later = self.git("rev-parse", "HEAD")
        self.assertEqual(inspect(self.root, "fixture", later, self.base, None)["state"], "unexpected_head")
        self.git("branch", "earlier", self.base)
        self.assertEqual(inspect(self.root, "earlier", later, self.base, None)["state"], "wrong_base")


if __name__ == "__main__":
    unittest.main()
