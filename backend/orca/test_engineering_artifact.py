import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import engineering_artifact as ea


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.repo = self.home / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        (self.repo / 'src').mkdir()
        (self.repo / 'src/a.py').write_text('old\n')
        (self.repo / 'link').symlink_to('src')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.base = self.git('rev-parse', 'HEAD').strip()
        self.dest = self.home / 'candidate'
        self.changes = [{'path': 'src/a.py', 'beforeSha256': ea.sha(b'old\n'), 'content': 'new\n'}]
        self.allowed = ['src/a.py', 'src/b.py']

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True)

    def run_artifact(self, guard=lambda: True):
        return ea.materialize(self.repo, self.dest, self.base,
            json.dumps({'baseCommit': self.base, 'changes': self.changes}), self.allowed, {'taskId': 't'}, guard)

    def test_real_files_exact_hash_and_original_unchanged(self):
        self.changes.append({'path': 'src/b.py', 'beforeSha256': None, 'content': 'created\n'})
        result = self.run_artifact()
        self.assertEqual((self.dest / 'files/src/a.py').read_text(), 'new\n')
        self.assertEqual((self.dest / 'files/src/b.py').read_text(), 'created\n')
        self.assertEqual(result['files'][0]['afterSha256'], ea.sha(b'new\n'))
        self.assertEqual(json.loads((self.dest / 'manifest.json').read_text()), result)
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertEqual(self.git('rev-parse', 'HEAD').strip(), self.base)
        self.assertFalse(result['published'])
        self.assertFalse(result['testsVerified'])

    def test_preimage_is_commit_not_dirty_worktree(self):
        (self.repo / 'src/a.py').write_text('uncommitted\n')
        self.run_artifact()
        self.assertEqual((self.repo / 'src/a.py').read_text(), 'uncommitted\n')

    def test_wrong_preimage_no_output(self):
        self.changes[0]['beforeSha256'] = 'a' * 64
        with self.assertRaises(ValueError): self.run_artifact()
        self.assertFalse(self.dest.exists())

    def test_unsafe_or_unapproved_path(self):
        for path in ('../x', '/x', '.git/config', 'src/c.py', 'src\\x'):
            self.changes[0]['path'] = path
            with self.assertRaises(ValueError): self.run_artifact()
        self.assertFalse(self.dest.exists())

    def test_symlink_ancestor_refused(self):
        self.allowed.append('link/a.py')
        self.changes[0]['path'] = 'link/a.py'
        self.changes[0]['beforeSha256'] = None
        with self.assertRaises(ValueError): self.run_artifact()
        self.assertFalse(self.dest.exists())

    def test_revoked_authorization_removes_partial_output(self):
        checks = iter([True, False])
        with self.assertRaises(ValueError): self.run_artifact(lambda: next(checks))
        self.assertFalse(self.dest.exists())

    def test_no_overwrite_and_no_writes_inside_repo(self):
        self.run_artifact()
        with self.assertRaises(FileExistsError): self.run_artifact()
        self.dest = self.repo / 'candidate'
        with self.assertRaises(ValueError): self.run_artifact()
        self.assertFalse(self.dest.exists())

    def test_duplicate_keys_and_file_directory_collision(self):
        with self.assertRaises(ValueError): ea.parse('{"baseCommit":"a","baseCommit":"b","changes":[]}', self.base, self.allowed)
        self.allowed += ['src', 'src/a.py']
        self.changes.append({'path': 'src', 'beforeSha256': None, 'content': 'collision'})
        with self.assertRaises(ValueError): self.run_artifact()

    def test_invalid_base_or_no_op_refused(self):
        original = self.base
        self.base = 'HEAD'
        with self.assertRaises(ValueError): self.run_artifact()
        self.base = original
        self.changes[0]['content'] = 'old\n'
        with self.assertRaises(ValueError): self.run_artifact()


if __name__ == '__main__': unittest.main()
