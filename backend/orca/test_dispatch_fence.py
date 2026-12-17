import json
from pathlib import Path
import tempfile
import unittest

from outbox import Outbox
from send_outbox import dispatch_one, SendFailed


class DispatchFence(unittest.TestCase):
    def test_unknown_outcome_no_automatic_or_bulk_retry(self):
        with tempfile.TemporaryDirectory() as d:
            db = Outbox(str(Path(d)/"outbox.db"))
            self.addCleanup(db.close)
            m, _ = db.enqueue({"queue_id":"x"}, topic="test", idempotency_key="x")
            calls = []
            def handler(payload):
                calls.append(payload)
                raise OSError("simulated commit failure after provider response")
            live = Path(d)/"outbox-live.json"
            r = dispatch_one(db, handler, live_path=live)
            self.assertEqual(r["state"], "dead")
            self.assertTrue(db.get(m.id).last_error.startswith("outcome_unknown:"))
            self.assertIsNone(dispatch_one(db,handler,live_path=live))
            self.assertEqual(len(calls),1)
            self.assertEqual(db.requeue_dead(),0)
            self.assertEqual(db.requeue_dead(m.id),0)
            self.assertEqual(db.requeue_dead(m.id,ack_uncertain=True),1)

    def test_expired_after_fence_not_redispatched(self):
        clock = [100.]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"outbox.db"
            db = Outbox(str(path),now_fn=lambda:clock[0],lease_seconds=5)
            m, _ = db.enqueue({"queue_id":"x"},topic="test",idempotency_key="x")
            claim = db.claim("worker")[0]
            self.assertTrue(db.begin_dispatch(claim.id,claim.lease_token))
            db.close()
            clock[0] += 6
            db = Outbox(str(path),now_fn=lambda:clock[0],lease_seconds=5)
            self.addCleanup(db.close)
            self.assertEqual(db.claim("other"),[])
            self.assertEqual(db.get(m.id).state,"dead")
            self.assertTrue(db.get(m.id).last_error.startswith("outcome_unknown:"))

    def test_known_preflight_failure_still_retries(self):
        with tempfile.TemporaryDirectory() as d:
            db=Outbox(str(Path(d)/"db"))
            self.addCleanup(db.close)
            m,_=db.enqueue({"queue_id":"x"},topic="test",idempotency_key="x")
            def handler(payload):
                raise SendFailed("preflight not sent")
            r=dispatch_one(db,handler,live_path=Path(d)/"live")
            self.assertEqual(r["state"],"failed")
            self.assertFalse(db.get(m.id).last_error.startswith("outcome_unknown:"))
