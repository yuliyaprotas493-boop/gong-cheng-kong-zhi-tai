import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
# prevent adapter import creating project data in test runs
_tmp=tempfile.TemporaryDirectory()
os.environ.setdefault('CREWVELA_DATA_DIR',_tmp.name)
import queue_bridge as q

class QueueBridge(unittest.TestCase):
    def test_failure_retry_success_no_duplicate_and_paid_gate(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'messages.jsonl'; db=Path(d)/'outbox.db'; live=Path(d)/'live.json'
            def records(): return [json.loads(x) for x in p.read_text().splitlines()]
            p.write_text('\n'.join(json.dumps(m) for m in [dict(id='one',to='gemini',text='hello',delivered=False),dict(id='paid',to='codex',text='hi',delivered=False)])+'\n')
            with patch.object(q,'LOG',str(Path(d)/'log')), patch.object(sys,'argv',['queue_bridge.py','--queue',str(p)]), patch.dict(os.environ,{'OUTBOX_DB':str(db),'OUTBOX_LIVE':str(live)}), patch.object(q.sendq,'DB_PATH',db), patch.object(q.sendq,'LIVE_PATH',live), patch.object(q.sendq,'BACKOFF_BASE',0.01), patch.object(q.adapter,'ask',return_value={'ok':False,'error':'offline','dispatchStarted':False}) as ask:
                self.assertEqual(q.main(),0); self.assertEqual(ask.call_count,1); self.assertFalse(records()[0]['delivered']); self.assertEqual(len(records()),2)
                self.assertEqual(json.loads(live.read_text())['counts']['failed'],1)
                import time; time.sleep(.03)
                ask.return_value={'ok':True,'reply':'done','id':'r','duration_s':.1}
                self.assertEqual(q.main(),0); self.assertTrue(records()[0]['delivered']); self.assertFalse(records()[1]['delivered']); self.assertEqual(len(records()),3)
                q.main(); self.assertEqual(ask.call_count,2); self.assertEqual(len(records()),3)
if __name__=='__main__': unittest.main()
