import copy
import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import engineering_artifact as ea
import engineering_delivery as ed
import test_engineering_artifact as base


class DeliveryTests(unittest.TestCase):
    setUp = base.ArtifactTests.setUp
    git = base.ArtifactTests.git

    def build(self, guard=lambda: True):
        output = json.dumps({'baseCommit': self.base, 'changes': self.changes})
        return ed.build(self.repo, self.dest, self.base, output, self.allowed,
                        {'taskId': 't', 'rootRevision': 1, 'planDigest': 'p'}, guard)

    @patch.dict("os.environ", CONSOLE_VERIFY_WORKTREE="1")
    def test_real_delivery_and_idempotent_recovery(self):
        report = self.build()
        self.assertEqual(report, self.build())
        self.assertTrue(report['patchApplyVerified'])
        self.assertFalse(report['projectTestsVerified'])
        self.assertFalse(report['published'])
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertEqual(json.loads((self.dest / 'delivery.json').read_text()), report)

    def test_tampered_patch_rejected(self):
        self.build()
        (self.dest / 'patch/candidate.patch').write_text('tampered')
        with self.assertRaises(ValueError): self.build()
        self.assertEqual((self.dest / 'patch/candidate.patch').read_text(), 'tampered')

    def test_incomplete_existing_destination_not_overwritten(self):
        self.dest.mkdir()
        (self.dest / 'keep').write_text('keep')
        with self.assertRaises(ValueError): self.build()
        self.assertEqual((self.dest / 'keep').read_text(), 'keep')

    def test_revocation_and_source_destination_refused(self):
        with self.assertRaises(ValueError): self.build(lambda: False)
        self.assertFalse(self.dest.exists())
        self.dest = self.repo / 'delivery'
        with self.assertRaises(ValueError): self.build()
        self.assertFalse(self.dest.exists())

    def test_record_retries_cas_not_duplicate_task(self):
        report = self.build()
        row = {'id': 't', 'root': 'g', 'revision': 2, 'state': 'completed',
               'textExecution': {'outputDigest': report['outputDigest']}}
        ledger = {'t': row, 'g': {'revision': 1, 'goalContract': {'digest': 'p'}}}
        saves = []
        class Conflict(Exception): pass
        class Store:
            def __init__(self, _): self.data = copy.deepcopy(ledger)
            def _task_ref(self, key): return self.data[key]
            def _check_text_revision(self, task, revision):
                if task['revision'] != revision: raise Conflict()
            def _require_unblocked_ancestry(self, _): pass
            def save(self):
                saves.append(1)
                if len(saves) == 1: raise Conflict()
                ledger.update(self.data)
        with patch.dict(sys.modules, {'channel_tasks': SimpleNamespace(ChannelTasks=Store, RevisionConflictError=Conflict)}):
            args = ('db', 't', 2, {**report, '_rootRevision': 1}, lambda: True)
            self.assertEqual(ed.record(*args), report)
            self.assertEqual(ed.record(*args), report)
            self.assertEqual(len(saves), 2)
            self.assertEqual(ledger['t']['revision'], 2)
            ledger['g']['revision'] = 2
            with self.assertRaises(ValueError): ed.record(*args)


if __name__ == '__main__': unittest.main()
