"""Offline ACP pipe isolation, memory bounds and liveness."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import io
import os
import queue
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import acp_client as ac
import acp_pipes as pipes

ECHO = """
import json, sys
for line in sys.stdin:
    obj = json.loads(line)
    print(json.dumps({"id": obj["id"], "result": [sys.argv[1], obj["params"]]}), flush=True)
"""


class SelectorTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(os.name == "posix", "selectable anonymous pipes")
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, CONSOLE_ACP_SELECTOR="1"))

    def peer(self, script=ECHO, arg="local"):
        client = ac.AcpClient([sys.executable, "-IS", "-c", script, str(arg)])
        self.stack.callback(client.close)
        return client

    def test_shared_reader_quits_after_last_client_no_transposition(self):
        count = 16
        clients = [self.peer(arg=i) for i in range(count)]
        hub = clients[0]._pipes[0]
        self.assertTrue(all(c._pipes[0] is hub for c in clients))
        def check(pair):
            i, c = pair
            for j in range(4):
                self.assertEqual(c.call("test", [i, j], 5)["result"], [str(i), [i, j]])
            c.close()
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(check, enumerate(clients)))
        hub.thread.join(3)
        self.assertFalse(hub.thread.is_alive())
        self.assertEqual(hub.pipes, {})
        self.assertTrue(all(c._reader_done.is_set() and c.p.returncode == 0 for c in clients))

    def test_streamed_utf8_crlf_and_eof_keep_text_readline_semantics(self):
        fake = SimpleNamespace(q=queue.Queue(), stderr_tail=[])
        stream = SimpleNamespace(encoding="utf-8", errors="strict", fileno=lambda: -1)
        sample = "你\r\n\nA\r\r去\nB\vC\n末\r"
        for split in range(1, len(sample.encode()) + 1):
            pipe = pipes._Pipe(fake, stream, 64)
            raw = sample.encode()
            for index in range(0, len(raw), split):
                pipe.feed(raw[index:index+split])
            pipe.feed(b"", final=True)
            expected = io.TextIOWrapper(io.BytesIO(raw), encoding="utf8").readlines()
            self.assertEqual([fake.q.get_nowait() for _ in expected], expected)
            self.assertTrue(fake.q.empty())
        pipe = pipes._Pipe(fake, stream, 2)
        pipe.feed("甲乙".encode(), final=True)
        self.assertEqual(fake.q.get_nowait(), "甲乙")
        with self.assertRaises(OverflowError):
            pipe.feed("甲乙\n".encode())

    def test_single_invalid_peer_does_not_interrupt_healthy_pipe(self):
        healthy = self.peer()
        broken = self.peer("import sys, os; sys.stdin.readline(); os.write(1, bytes([255, 10]))")
        self.assertIs(healthy._pipes[0], broken._pipes[0])
        self.assertIn("stdout reader failed", broken.call("test", {}, 3)["error"]["message"])
        self.assertEqual(healthy.call("test", {}, 3)["result"], ["local", {}])

    def test_drain_noisy_stderr_and_accept_final_frame_without_newline(self):
        noisy = self.peer("""
import os, sys
sys.stdin.readline()
for i in range(80):
    os.write(2, b'X' * 16384 + bytes([255, 10]))
os.write(2, b'last' + bytes([10]))
os.write(1, b'{"id":1,"result":"ok"}')
""")
        self.assertEqual(noisy.call("test", {}, 5)["result"], "ok")
        self.assertLessEqual(len(noisy.stderr_tail), 8)
        self.assertTrue(all(len(s) <= ac.MAX_ACP_STDERR_LINE_CHARS for s in noisy.stderr_tail))
        self.assertEqual(noisy.stderr_tail[-1], "last")

    def test_queue_flood_does_not_block_another_lane(self):
        healthy = self.peer()
        with patch.object(ac, "MAX_ACP_QUEUED_MESSAGES", 1):
            flood = self.peer("import os; os.write(1, b'{}\\n' * 40)")
        self.assertTrue(flood._reader_done.wait(3))
        self.assertIn("queue exceeded", flood._reader_error)
        self.assertEqual(flood.q.qsize(), 1)
        self.assertEqual(healthy.call("test", ["ok"], 3)["result"], ["local", ["ok"]])

    def test_closed_response_pipe_prevents_new_prompt(self):
        peer = self.peer("""
import os, sys
os.close(1)
sys.exit(41 if sys.stdin.readline() else 0)
""")
        self.assertTrue(peer._reader_done.wait(3))
        self.assertIsNone(peer.call("session/prompt", {}, 1))
        peer.close()
        self.assertEqual(peer.p.returncode, 0)

    def test_final_frame_racing_queue_timeout_is_consumed(self):
        peer = self.peer("import sys; sys.stdin.readline(); print('{\"id\":1,\"result\":42}', flush=True)")
        original = peer.q.get
        def raced(*args, **kwargs):
            if not peer._reader_done.is_set():
                self.assertTrue(peer._reader_done.wait(2))
                raise queue.Empty
            return original(*args, **kwargs)
        with patch.object(peer.q, "get", raced):
            self.assertEqual(peer.call("test", {}, 3)["result"], 42)

    def test_short_burst_is_bounded_by_count_and_actual_string_storage(self):
        stream = pipes.FrameQueue(256, 2048)
        line = "🌏" * 300
        stream.put_nowait(line)
        with self.assertRaises(queue.Full):
            stream.put_nowait(line)
        self.assertEqual(stream.get_nowait(), line)
        self.assertEqual(stream.pending_bytes, 0)
        stream.put_nowait(line)
        stream.put_nowait(None)
        self.assertEqual(stream.get_nowait(), line)
        self.assertIsNone(stream.get_nowait())
        self.assertEqual(stream.pending_bytes, 0)
        peer = self.peer("""
import sys, os
sys.stdin.readline()
update = b'{"method":"session/update","params":{"update":{"sessionUpdate":"agent_message_chunk","content":{"text":"ok"}}}}' + bytes([10])
os.write(1, update * 40 + b'{"id":1,"result":{"stopReason":"end_turn"}}' + bytes([10]))
""")
        self.assertEqual(peer.call("session/prompt", {}, 3)["result"]["stopReason"], "end_turn")
        self.assertEqual(peer.text_parts, ["ok"] * 40)

    def test_update_name_must_be_a_bounded_string(self):
        for raw in ('["nested"]', '"' + 'a' * 129 + '"'):
            peer = self.peer("""import sys
sys.stdin.readline()
print('{"method":"session/update","params":{"update":{"sessionUpdate":' + sys.argv[1] + '}}}', flush=True)
""", raw)
            reply = peer.call("session/prompt", {}, 3)
            self.assertIn("update name", reply["error"]["message"])
            self.assertEqual(peer.updates, [])
            self.assertFalse(peer.cancel_requested)

    def test_peer_not_reading_times_out_and_transport_cannot_be_reused(self):
        peer = self.peer("import time; time.sleep(10)")
        start = time.monotonic()
        response = peer.call("session/prompt", {"payload": "x" * (2 << 20)}, .25)
        self.assertIsNone(response)
        self.assertIn("write failed", peer._reader_error)
        self.assertFalse(peer.cancel_requested)
        self.assertLess(time.monotonic() - start, 2)
        peer.p.wait(2)
        self.assertIn("write failed", peer.call("initialize", {}, 1)["error"]["message"])

    def test_cancel_during_partial_write_is_never_reported_as_sent(self):
        peer = self.peer("import time; time.sleep(10)")
        decisions = iter([False, True])
        peer.cancel_check = lambda: next(decisions)
        self.assertIsNone(peer.call("session/prompt", {"payload": "x" * (2 << 20)}, 3))
        self.assertTrue(peer.cancel_requested)
        self.assertEqual(peer.cancel_phase, "in_flight")
        self.assertEqual(peer.cancel_error, "send_failed")
        self.assertFalse(peer.cancel_sent)
        peer.p.wait(2)

    def test_failed_registration_reaps_process_and_leaves_other_readers_alive(self):
        healthy = self.peer()
        old = pipes._Hub.register
        spawned = []
        def fail(hub, pair):
            old(hub, pair[:1])
            spawned.append(pair[0].client.p)
            raise OSError("registration failed")
        with patch.object(pipes._Hub, "register", fail):
            with self.assertRaisesRegex(OSError, "registration failed"):
                self.peer()
        self.assertIsNotNone(spawned[0].poll())
        self.assertTrue(all(s.closed for s in (spawned[0].stdin, spawned[0].stdout, spawned[0].stderr)))
        self.assertEqual(healthy.call("test", 2, 3)["result"], ["local", 2])

    def test_reusing_file_descriptors_does_not_deliver_old_events(self):
        live = self.peer(arg="live")
        hub = live._pipes[0]
        for i in range(12):
            p = self.peer(arg=i)
            self.assertIs(hub, p._pipes[0])
            p.send(dict(id=17, params=i))
            p.close()
            self.assertEqual(live.call("test", i, 3)["result"], ["live", i])
        with pipes._lock:
            self.assertEqual(len(hub.pipes), 2)

    def test_rollback_switch_uses_compatible_reader(self):
        with patch.dict(os.environ, CONSOLE_ACP_SELECTOR="0"):
            client = self.peer()
        self.assertIsNone(client._pipes)
        self.assertEqual(client.call("test", "旧", 3)["result"], ["local", "旧"])
