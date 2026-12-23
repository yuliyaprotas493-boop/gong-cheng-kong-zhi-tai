"""Exercise the SSE write loop with one deliberately stalled subscriber."""
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlparse

from sse_server import ChannelStore, EventBus, EV_CUSTOM, EV_DELTA, EV_SNAPSHOT, _Handler


class SlowReader(unittest.TestCase):
    def test_blocked_write_does_not_stop_delivery_and_gap_resyncs(self):
        bus = EventBus(buffer_size=2)
        store = ChannelStore(bus, {"quota": "unused"})
        store.set_state("quota", {"value": 0}, publish=False)
        app = SimpleNamespace(bus=bus, store=store, heartbeat=0.05, stopping=threading.Event())
        blocked, release = threading.Event(), threading.Event()
        slow, fast = Queue(), Queue()

        def serve(inbox):
            def write(wire):
                if wire.startswith(b"id: "):
                    event = json.loads(wire.split(b"\ndata: ", 1)[1])
                    if inbox is slow and event["seq"] == 1:
                        blocked.set()
                        if not release.wait(10):
                            raise AssertionError("slow reader never released")
                    inbox.put(event)
                return len(wire)

            handler = Mock(app=app, headers={"Last-Event-ID": "0"})
            handler.wfile.write.side_effect = write
            _Handler._serve_sse(handler, urlparse("/events"))

        with ThreadPoolExecutor(max_workers=3) as pool:
            readers = [pool.submit(serve, inbox) for inbox in (slow, fast)]
            try:
                # A separate publisher lets the test unwind even if a write holds a lock.
                for seq in range(1, 5):
                    published = pool.submit(store.set_state, "quota", {"value": seq}).result(timeout=2)
                    self.assertEqual(published["seq"], seq)
                    self.assertEqual(fast.get(timeout=2), published)
                    if seq == 1:
                        self.assertTrue(blocked.wait(2))
                self.assertTrue(slow.empty())
                release.set()
                self.assertEqual(slow.get(timeout=2)["seq"], 1)
                notice = slow.get(timeout=2)
                self.assertEqual(notice["type"], EV_CUSTOM)
                self.assertEqual(notice["data"], {
                    "name": "resync_required", "value": {"lastEventId": 1, "latestSeq": 4}
                })
                snapshot = slow.get(timeout=2)
                self.assertEqual((snapshot["type"], snapshot["seq"]), (EV_SNAPSHOT, 4))
                self.assertEqual(snapshot["data"]["snapshot"], {"value": 4})

                # Both subscribers should now receive the same next delta.
                delta = pool.submit(store.set_state, "quota", {"value": 5}).result(timeout=2)
                self.assertEqual(delta["type"], EV_DELTA)
                for inbox in (slow, fast):
                    self.assertEqual(inbox.get(timeout=2), delta)
            finally:
                release.set()
                app.stopping.set()
                for reader in readers:
                    reader.result(timeout=2)
