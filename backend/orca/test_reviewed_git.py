import unittest
from unittest.mock import patch
import reviewed_git


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.base, self.commit = "b"*40, "a"*40
        self.branch = "console/delivery-" + "c"*64
        self.existing = []
        self.remote = self.commit
        self.main = self.base

    def api(self, repo, path, body=None):
        if path == "git/ref/heads/main":
            return {"object":{"sha":self.main}}
        if path.startswith("git/matching-refs/"):
            return [self.branch] if self.remote else []
        if path.startswith("git/ref/heads/"):
            return {"object":{"sha":self.remote}}
        if path.startswith("pulls?"):
            return self.existing
        self.assertEqual(path, "pulls")
        self.assertTrue(body["draft"])
        row = dict(state="open", draft=True, html_url="draft",
                   head=dict(sha=self.commit, ref=self.branch, repo=dict(full_name=repo)),
                   base=dict(sha=self.main, ref="main"))
        self.existing.append(row)
        return row

    def publish(self):
        return reviewed_git.draft(".", "org/repo", self.branch, self.base, self.commit,
                                  lambda: True, objects="/private", api=self.api)

    def test_reconcile_and_branch_drift(self):
        self.assertEqual(self.publish(), "draft")
        self.assertEqual(self.publish(), "draft")
        self.assertEqual(len(self.existing), 1)
        self.remote = "d"*40
        with self.assertRaises(ValueError):
            self.publish()
        self.remote = None
        self.main = "e"*40
        with patch("subprocess.run") as run, self.assertRaises(ValueError):
            self.publish()
        run.assert_not_called()
