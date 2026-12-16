import copy
import hashlib
import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from receipt_recovery import recover_claim


@contextmanager
def lock(path):
    yield


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'resource-receipts' / 'task-one.json'
        self.path.parent.mkdir()
        self.prompt = 'original input'
        self.kw = dict(seat='bing.1', action='research', effort='min', allow_subscription=False, scope='root')
        self.resources = SimpleNamespace(lock=lock, identifier=lambda x: isinstance(x, str) and x == 'task-one')
        self.task = {'state':'running', 'owner':'bing.1', 'revision':4, 'textExecution':{
            'seat':'bing.1', 'action':'research', 'effort':'min', 'allowSubscription':False,
            'scope':'root', 'inputDigest':hashlib.sha256(self.prompt.encode()).hexdigest(),
            'status':'claimed', 'claimRevision':4, 'invocation':'task-one'}}
        self.receipt = {'invocation':'task-one', 'seat':'bing.1', 'state':'completed', 'output':'reply',
            'fingerprint':hashlib.sha256(json.dumps(['bing.1','research',None,self.prompt,['text'],'min',False],
                ensure_ascii=False,sort_keys=True).encode()).hexdigest()}

    def write(self):
        self.path.write_text(json.dumps(self.receipt))

    def recover(self, **kw):
        return recover_claim(self.root, self.task, self.prompt, resources=self.resources, **{**self.kw, **kw})

    def test_completed_reused_without_modifying_receipt(self):
        self.write()
        before = self.path.read_bytes()
        self.assertEqual(self.recover(), self.receipt)
        self.assertEqual(self.path.read_bytes(), before)

    def test_missing_receipt_requires_reconciliation(self):
        self.assertEqual(self.recover()['state'],'missing_receipt')
        self.assertFalse(self.path.exists())

    def test_uncertain_receipt_never_replayed(self):
        self.receipt['state']='in_flight'
        self.write()
        self.assertEqual(self.recover()['state'],'needs_review')

    def test_resource_waiting_recovers_only_existing_state(self):
        self.receipt['state']='resource_waiting'
        self.write()
        self.assertEqual(self.recover()['state'],'resource_waiting')

    def test_mismatched_fingerprint_never_promoted(self):
        self.receipt['fingerprint']='wrong'
        self.write()
        self.assertEqual(self.recover()['state'],'needs_review')

    def test_corruption_does_not_overwrite(self):
        self.path.write_text('broken')
        self.assertEqual(self.recover()['state'],'needs_review')
        self.assertEqual(self.path.read_text(),'broken')

    def test_stale_or_paused_claim_refused(self):
        for key, value in [('revision',5),('state','paused'),('owner','other')]:
            old = self.task[key]
            self.task[key]=value
            with self.assertRaises(ValueError): self.recover()
            self.task[key]=old

    def test_changed_authorization_refused(self):
        for kw in [dict(scope='new'), dict(effort='max'), dict(allow_subscription=True), dict(action='document')]:
            with self.assertRaises(ValueError): self.recover(**kw)


if __name__ == '__main__': unittest.main()
