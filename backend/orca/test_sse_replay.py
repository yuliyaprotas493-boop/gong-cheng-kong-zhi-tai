import unittest
from unittest.mock import patch

import sse_replay
from sse_server import ChannelStore, EventBus, EV_SNAPSHOT, SSEServer
from test_sse_outbox import SSEClient


class BoundedReplay(unittest.TestCase):
    def test_shared_immutable_bytes_and_unicode(self):
        bus = EventBus()
        body = {"message": "通知\n第二行", "odd": "\ud800"}
        with patch.object(sse_replay, "format_sse", wraps=sse_replay.format_sse) as encode:
            bus.publish("STATE_SNAPSHOT", "work", body)
            first = bus.frames(0)[0][0]
            body["message"] = "mutated"
            for _ in range(8):
                self.assertIs(bus.frames(0)[0][0].wire, first.wire)
            self.assertEqual(encode.call_count, 1)
        self.assertEqual(bus.since(0)[0][0]["data"]["message"], "通知\n第二行")
        self.assertEqual(bus.retained_bytes, len(first.wire))

    def test_eviction_hole_and_recovery(self):
        bus = EventBus(buffer_bytes=400)
        bus.publish("A", "one", "x"*200)
        bus.publish("A", "one", "y"*200)
        self.assertEqual(bus.frames(0), ([], True))
        self.assertFalse(bus.frames(1)[1])
        bus.publish("A", "one", "z"*500)
        self.assertEqual(bus.retained_bytes, 0)
        self.assertEqual(bus.frames(2), ([], True))
        bus.publish("A", "one", "new")
        self.assertTrue(bus.frames(2)[1])
        self.assertEqual(bus.frames(3)[0][0].seq, 4)

    def test_catchup_chunks_and_future_cursor(self):
        bus = EventBus()
        for i in range(150):
            bus.publish("A", "one", i)
        self.assertTrue(bus.frames(151)[1])
        seen = []
        while len(seen) < 150:
            batch, gap = bus.frames(len(seen))
            self.assertFalse(gap)
            self.assertTrue(0 < len(batch) <= 64)
            seen.extend(frame.seq for frame in batch)
        self.assertEqual(seen, list(range(1, 151)))

    def test_abort_patch_on_large_change(self):
        bus = EventBus()
        store = ChannelStore(bus, {})
        store.set_state("one", [], publish=False)
        event = store.set_state("one", list(range(10000)))
        self.assertEqual(event["type"], EV_SNAPSHOT)

    def test_http_oversize_frame_sends_current_snapshot(self):
        server = SSEServer(port=0, watch={"quota": "/nonexistent/elastic-test"},
                           buffer_bytes=100, host_files={}, heartbeat=0.2,
                           token="test-token-0123456789abcdef0123456789").start()
        self.addCleanup(server.stop)
        cursor = server.bus.latest_seq
        server.store.set_state("quota", {"value": "x"*300})
        client = SSEClient(server.port, last_event_id=cursor)
        self.addCleanup(client.close)
        client.wait_for(lambda e: e["event"] == "CUSTOM")
        snap = client.wait_for(lambda e: e["event"] == EV_SNAPSHOT)[0]
        self.assertEqual(snap["data"]["data"]["snapshot"]["value"], "x"*300)
