"""Offline regression tests for optimized hot paths; no real model calls."""
import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from outbox import Outbox
from sse_server import EventBus, ChannelStore, apply_json_patch
from send_outbox import write_live
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'collector'))
import collector

class OptimizedBackend(unittest.TestCase):
    def test_file_unchanged_no_read_and_partial_retry(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'snap.json'; p.write_text('{"list":[1]}')
            bus = EventBus(); store = ChannelStore(bus, {'x': str(p)})
            store._scan_once(); seq = bus.latest_seq
            with patch('builtins.open', side_effect=AssertionError('unchanged read')):
                store._scan_once()
            self.assertEqual(seq, bus.latest_seq)
            p.write_text('{'); store._scan_once(); self.assertEqual(seq, bus.latest_seq)
            p.write_text('{"list":[1,2]}'); store._scan_once()
            events, gap = bus.since(seq); self.assertFalse(gap)
            self.assertEqual(apply_json_patch({'list':[1]}, events[0]['data']['delta']), {'list':[1,2]})
            self.assertEqual(store.snapshot_bundle(), (bus.latest_seq, {'x': {'list':[1,2]}}))
    def test_future_and_evicted_cursors(self):
        bus = EventBus(buffer_size=2, initial_seq=100)
        for i in range(4): bus.publish('X','x',i)
        self.assertTrue(bus.since(101)[1]); self.assertTrue(bus.since(999)[1]); self.assertFalse(bus.since(102)[1])
    def test_newest_over_100k(self):
        ob = Outbox()
        try:
            ob._db.execute("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<100060) INSERT INTO outbox(payload,max_attempts,created_at,updated_at) SELECT '{}',5,x,x FROM n")
            with tempfile.TemporaryDirectory() as d:
                doc = write_live(ob, Path(d)/'live.json')
            self.assertEqual(doc['total'], 100060)
            self.assertEqual([x['outboxId'] for x in doc['items']], list(range(100060,100010,-1)))
        finally: ob.close()
    def test_race_expired_lease_renewed(self):
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d)/'q.db'); clock = [100.0]
            a = Outbox(db, now_fn=lambda:clock[0], lease_seconds=10)
            b = Outbox(db, now_fn=lambda:clock[0], lease_seconds=10)
            try:
                a.enqueue({'x':1}); msg=a.claim('worker')[0]; clock[0]=111
                original = a._row
                def renewed(row):
                    m=original(row); b.extend_lease(m.id,m.lease_token,30); return m
                with patch.object(a,'_row',side_effect=renewed):
                    self.assertEqual(a.reclaim_expired()['reclaimed'],0)
                self.assertEqual(a.get(msg.id).state,'sending')
            finally: a.close(); b.close()
    def test_cross_connection_ack_result(self):
        with tempfile.TemporaryDirectory() as d:
            db=str(Path(d)/'q.db'); a=Outbox(db); b=Outbox(db)
            try:
                a.enqueue({}); msg=a.claim('w')[0]; original=a._fetch
                def raced(mid):
                    m=original(mid); self.assertTrue(b.ack(mid,msg.lease_token)); return m
                with patch.object(a,'_fetch',side_effect=raced):
                    self.assertFalse(a.ack(msg.id,msg.lease_token))
            finally: a.close(); b.close()
    def test_stream_and_timestamp(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'log'; p.write_bytes(b'{"a":1}\n{"a":2}\n42\n{bad\n')
            self.assertEqual(list(collector.read_jsonl(p)), [{'a':1},{'a':2}])
            self.assertEqual(list(collector.read_jsonl(p, len(b'{"a":2}\n42\n{bad\n'))), [{'a':2}])
        self.assertEqual(collector.timestamp_ms('2026-12-16T12:00:00.123+08:00'),collector.timestamp_ms('2026-12-16T04:00:00.123Z'))

if __name__=='__main__': unittest.main()
