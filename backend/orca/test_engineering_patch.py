import json
import unittest
from pathlib import Path

import engineering_artifact as ea
import engineering_patch as ep
import test_engineering_artifact as base


class PatchTests(unittest.TestCase):
    setUp = base.ArtifactTests.setUp
    git = base.ArtifactTests.git
    run_artifact = base.ArtifactTests.run_artifact

    def prepare(self):
        self.output = json.dumps({'baseCommit': self.base, 'changes': self.changes})
        self.run_artifact()
        self.verified = self.home / 'verified'

    def verify(self, guard=lambda: True):
        return ep.verify_patch(self.repo, self.dest, self.verified, self.base, self.output, self.allowed, {'taskId': 't'}, guard)

    def test_real_patch_modification_and_new_file(self):
        self.changes.append({'path': 'src/b.py', 'beforeSha256': None, 'content': 'new file without newline'})
        self.prepare()
        result = self.verify()
        patch = (self.verified / 'candidate.patch').read_bytes()
        self.assertEqual(result['patchSha256'], ea.sha(patch))
        self.assertEqual(result['filesVerified'], 2)
        self.assertTrue(result['patchApplyVerified'])
        self.assertFalse(result['projectTestsVerified'])
        self.assertFalse(result['published'])
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertEqual(self.git('rev-parse', 'HEAD').strip(), self.base)
        self.assertEqual(json.loads((self.verified / 'verification.json').read_text()), result)

    def test_empty_replacement(self):
        self.changes[0]['content'] = ''
        self.prepare()
        self.assertTrue(self.verify()['patchApplyVerified'])

    def test_candidate_tamper_refused(self):
        self.prepare()
        (self.dest / 'files/src/a.py').write_text('tampered')
        with self.assertRaises(ValueError): self.verify()
        self.assertFalse(self.verified.exists())

    def test_extra_file_refused(self):
        self.prepare()
        (self.dest / 'extra').write_text('unapproved')
        with self.assertRaises(ValueError): self.verify()

    def test_symlink_refused(self):
        self.prepare()
        p = self.dest / 'files/src/a.py'
        p.unlink(); p.symlink_to(self.repo / 'src/a.py')
        with self.assertRaises(ValueError): self.verify()

    def test_revocation_cleans_verification(self):
        self.prepare()
        answers = iter([True, True, False])
        with self.assertRaises(ValueError): self.verify(lambda: next(answers))
        self.assertFalse(self.verified.exists())

    def test_dirty_source_unchanged(self):
        self.prepare()
        (self.repo / 'src/a.py').write_text('dirty')
        self.assertTrue(self.verify()['patchApplyVerified'])
        self.assertEqual((self.repo / 'src/a.py').read_text(), 'dirty')

    def test_no_overwrite_or_inside_source(self):
        self.prepare()
        self.verify()
        with self.assertRaises(FileExistsError): self.verify()
        self.verified = self.repo / 'verified'
        with self.assertRaises(ValueError): self.verify()


if __name__ == '__main__':
    unittest.main()
