import copy
import importlib.util
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from durable_files import atomic_json
from unittest.mock import patch


class ChannelError(Exception):
    pass


class Conflict(ChannelError):
    pass


class ClaimRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.row = {'id':'a','revision':1,'owner':'bing.1','state':'queued'}
        self.attempts = 0
        self.sent = 0
        self.change_task = False
        self.fail_always = False
        outer = self
        class Store:
            def __init__(self, db): pass
            def get_task(self, key): return copy.deepcopy(outer.row)
            def _check_text_revision(self, row, expected):
                if row['revision'] != expected: raise Conflict('task changed')
            def begin_text(self, key, **kw):
                self._check_text_revision(outer.row,kw['expected_revision'])
                outer.attempts += 1
                if outer.attempts == 1 or outer.fail_always:
                    if outer.change_task: outer.row['revision'] += 1
                    raise Conflict('snapshot conflict')
                outer.row.update(revision=2,state='running',textExecution={'invocation':'task-a','dispatchGeneration':kw['dispatch_generation']})
                return copy.deepcopy(outer.row),'input'
            def cancellation_check(self, task): return lambda: False
            def text_authorized(self,*a): return True
            def apply_text_receipt(self,key,receipt,**kw):
                if receipt['state'] != 'completed': raise AssertionError('unexpected authority failure')
                return {'id':key,'state':'waiting','textExecution':{'status':'review_required'}}
        def run_bound(*a,**kw):
            self.assertTrue(kw['before_prompt']())
            self.sent += 1
            record = {'state':'completed','invocation':'task-a','dispatchGeneration':kw['dispatch_generation']}
            atomic_json(self.root / "resource-receipts" / "task-a.json", record)
            return record
        mr=SimpleNamespace(org=SimpleNamespace(permits=lambda *_:True), lock=lambda *_:nullcontext(),open_client=lambda *_:None,run_bound=run_bound)
        cfg=SimpleNamespace(snapshot=lambda *_:(None,{'seats':{'bing.1':{'bindings':[]}}},{},'rev'))
        cfg.read_locked=lambda *_:cfg.snapshot()[:3]
        cfg.revision=lambda *_:'rev'
        modules={'model_resources':mr,'resource_config':cfg,'channel_tasks':SimpleNamespace(ChannelTasks=Store,ChannelTaskError=ChannelError,BlockedError=ChannelError,RevisionConflictError=Conflict)}
        spec=importlib.util.spec_from_file_location('isolated_task_text',Path(__file__).with_name('task_text.py'))
        self.tt=importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules',modules): spec.loader.exec_module(self.tt)
    def run_claim(self):
        return self.tt.run_task(self.root/'db.json',self.root,'a',seat='bing.1',action='research',expected_revision=1)
    def test_unrelated_conflict_retry_one_prompt(self):
        self.assertEqual(self.run_claim()['state'],'waiting')
        self.assertEqual((self.attempts,self.sent),(2,1))
    def test_actual_task_revision_change_not_retried(self):
        self.change_task=True
        with self.assertRaises(Conflict): self.run_claim()
        self.assertEqual((self.attempts,self.sent),(1,0))
    def test_conflict_retry_bounded(self):
        self.fail_always=True
        with self.assertRaises(Conflict): self.run_claim()
        self.assertEqual((self.attempts,self.sent),(3,0))


if __name__ == '__main__': unittest.main()
