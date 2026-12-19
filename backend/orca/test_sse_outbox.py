#!/usr/bin/env python3
"""test_sse_outbox.py — SSE + outbox 真测（起真服务、真 socket、真 sqlite）。

跑：python3 -m unittest test_sse_outbox -v
覆盖：初始快照 / 文件变化增量推送 / heartbeat / Last-Event-ID 断线续传 /
      缓冲淘汰 gap 时 resync / outbox 五态流转 / 退避 / 租约过期回收+fencing /
      死信重投 / 幂等键防重复 / 并发 claim 不双领 / 落盘重启不丢。
"""
import json
import os
import socket
import tempfile
import threading
import time
import unittest

from outbox import STATES, Outbox
from sse_server import (FAST_MAX_BYTES, HostFiles, SSEServer,
                        apply_json_patch, json_patch_diff)

CHANNELS = ("sessions", "quota", "health", "context")


# ---------------- SSE 测试客户端（真 socket 解析 event-stream） ----------------
class SSEClient:
    def __init__(self, port, path="/events", last_event_id=None):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        headers = [f"GET {path} HTTP/1.1", "Host: 127.0.0.1",
                   "Accept: text/event-stream",
                   "X-Console-Token: test-token-0123456789abcdef0123456789"]
        if last_event_id is not None:
            headers.append(f"Last-Event-ID: {last_event_id}")
        self.sock.sendall(("\r\n".join(headers) + "\r\n\r\n").encode())
        self.buf = b""
        self.events = []      # [{id,event,data(dict)}]
        self.comments = []    # heartbeat 注释行
        self._lock = threading.Lock()
        self._dead = False
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self):
        try:
            while not self._dead:
                chunk = self.sock.recv(65536)
                if not chunk:
                    return
                self.buf += chunk
                # 跳过 HTTP 响应头
                if b"\r\n\r\n" in self.buf and not getattr(self, "_head_done", False):
                    _, self.buf = self.buf.split(b"\r\n\r\n", 1)
                    self._head_done = True
                while b"\n\n" in self.buf:
                    block, self.buf = self.buf.split(b"\n\n", 1)
                    self._parse(block.decode("utf-8", "replace"))
        except OSError:
            return

    def _parse(self, block):
        ev = {"id": None, "event": None, "data": None}
        for line in block.splitlines():
            if line.startswith(":"):
                with self._lock:
                    self.comments.append(line)
            elif line.startswith("id:"):
                ev["id"] = int(line[3:].strip())
            elif line.startswith("event:"):
                ev["event"] = line[6:].strip()
            elif line.startswith("data:"):
                ev["data"] = json.loads(line[5:].strip())
        if ev["event"]:
            with self._lock:
                self.events.append(ev)

    def wait_for(self, pred, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                got = [e for e in self.events if pred(e)]
            if got:
                return got
            time.sleep(0.02)
        with self._lock:
            raise AssertionError(
                f"timeout waiting SSE; got={[(e['id'], e['event'], e['data'].get('channel')) for e in self.events]} "
                f"comments={self.comments}")

    def snapshot_events(self):
        with self._lock:
            return list(self.events)

    def close(self):
        self._dead = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def write_json(path, obj):
    # 原子写，模拟采集器落盘，避免读到半截
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


class TestSSE(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sse-test-")
        self.paths = {}
        for ch in CHANNELS:
            p = os.path.join(self.dir, f"{ch}-live.json")
            write_json(p, {"channel": ch, "value": 0, "nested": {"n": 0}})
            self.paths[ch] = p
        self.srv = SSEServer("127.0.0.1", 0, watch=self.paths,
                             heartbeat=0.2, poll_interval=0.05,
                             host_files={},
                             token="test-token-0123456789abcdef0123456789").start()
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        self.srv.stop()

    def connect(self, **kw):
        c = SSEClient(self.srv.port, **kw)
        self.clients.append(c)
        return c

    def test_initial_snapshot_all_channels_and_heartbeat(self):
        c = self.connect()
        for ch in CHANNELS:
            got = c.wait_for(lambda e, ch=ch: e["event"] == "STATE_SNAPSHOT"
                             and e["data"]["channel"] == ch)
            self.assertEqual(got[0]["data"]["data"]["snapshot"]["value"], 0)
            self.assertIsNotNone(got[0]["id"])  # 带 id/seq
        # heartbeat 注释行（0.2s 间隔，1.5s 内必到）
        deadline = time.time() + 1.5
        while time.time() < deadline and not c.comments:
            time.sleep(0.02)
        self.assertTrue(any("heartbeat" in x for x in c.comments),
                        f"no heartbeat, comments={c.comments}")

    def test_file_change_pushes_delta_patch_applies(self):
        c = self.connect()
        c.wait_for(lambda e: e["event"] == "STATE_SNAPSHOT"
                   and e["data"]["channel"] == "quota")
        write_json(self.paths["quota"],
                   {"channel": "quota", "value": 42, "nested": {"n": 1},
                    "extra": "new"})
        got = c.wait_for(lambda e: e["event"] == "STATE_DELTA"
                         and e["data"]["channel"] == "quota")
        ev = got[0]
        self.assertIn("value", ev["data"]["data"]["changedKeys"])
        # patch 真能把旧状态变新状态
        old = {"channel": "quota", "value": 0, "nested": {"n": 0}}
        new = apply_json_patch(old, ev["data"]["data"]["delta"])
        self.assertEqual(new, {"channel": "quota", "value": 42,
                               "nested": {"n": 1}, "extra": "new"})

    def test_last_event_id_resume_no_dup_no_loss(self):
        c = self.connect()
        c.wait_for(lambda e: e["event"] == "STATE_SNAPSHOT")
        write_json(self.paths["sessions"],
                   {"channel": "sessions", "value": 1, "nested": {"n": 0}})
        first = c.wait_for(lambda e: e["event"] == "STATE_DELTA")[0]
        last_seq = first["id"]
        c.close()
        time.sleep(0.1)
        # 断线期间发生两次变化（间隔 > poll，确保两条独立事件）
        write_json(self.paths["sessions"],
                   {"channel": "sessions", "value": 2, "nested": {"n": 0}})
        time.sleep(0.25)
        write_json(self.paths["health"],
                   {"channel": "health", "value": 9, "nested": {"n": 0}})
        time.sleep(0.25)
        c2 = self.connect(last_event_id=last_seq)
        got = c2.wait_for(lambda e: e["id"] and e["id"] > last_seq + 1)
        replayed = [e for e in c2.snapshot_events() if e["id"] > last_seq]
        self.assertEqual([e["id"] for e in replayed],
                         [last_seq + 1, last_seq + 2])  # 不重不漏、顺序对
        self.assertEqual([e["data"]["channel"] for e in replayed],
                         ["sessions", "health"])
        self.assertFalse(any(e["event"] == "STATE_SNAPSHOT"
                             for e in c2.snapshot_events()),
                         "续传成功时不该重发全量快照")

    def test_gap_triggers_resync_snapshot(self):
        # 小缓冲服务：淘汰后旧 Last-Event-ID 必须 resync，不能假装续上
        srv = SSEServer("127.0.0.1", 0, watch=self.paths, heartbeat=5,
                        poll_interval=60, buffer_size=3, host_files={},
                        token="test-token-0123456789abcdef0123456789").start()
        try:
            for i in range(1, 8):
                srv.store.set_state("quota", {"channel": "quota", "value": i})
            c = SSEClient(srv.port, last_event_id=1)
            self.clients.append(c)
            got = c.wait_for(lambda e: e["event"] == "CUSTOM"
                             and e["data"]["data"]["name"] == "resync_required")
            self.assertEqual(got[0]["data"]["data"]["value"]["lastEventId"], 1)
            snaps = c.wait_for(lambda e: e["event"] == "STATE_SNAPSHOT"
                               and e["data"]["channel"] == "quota")
            self.assertEqual(snaps[0]["data"]["data"]["snapshot"]["value"], 7)
        finally:
            srv.stop()

    def test_channel_filter(self):
        c = self.connect(path="/events?channels=quota")
        c.wait_for(lambda e: e["event"] == "STATE_SNAPSHOT")
        time.sleep(0.2)
        chans = {e["data"]["channel"] for e in c.snapshot_events()}
        self.assertEqual(chans, {"quota"})

    def test_json_patch_diff_unit(self):
        old = {"a": [1, 2, 3], "b": {"x": 1}, "gone": True}
        new = {"a": [1, 9], "b": {"x": 1, "y": 2}}
        self.assertEqual(apply_json_patch(old, json_patch_diff(old, new)), new)
        self.assertEqual(json_patch_diff(old, old), [])


# ---------------- outbox ----------------
class FakeClock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class TestOutbox(unittest.TestCase):
    def make(self, clock, **kw):
        kw.setdefault("backoff_base", 2.0)
        kw.setdefault("backoff_cap", 10.0)
        kw.setdefault("lease_seconds", 30.0)
        return Outbox(":memory:", now_fn=clock, **kw)

    def test_five_state_flow_and_backoff_gate(self):
        clock = FakeClock()
        ob = self.make(clock, max_attempts=3)
        msg, created = ob.enqueue({"text": "hi"}, topic="chat",
                                  idempotency_key="k1")
        self.assertTrue(created)
        self.assertEqual(ob.get(msg.id).state, "queued")

        claimed = ob.claim("w1")
        self.assertEqual([m.id for m in claimed], [msg.id])
        self.assertEqual(claimed[0].state, "sending")
        self.assertEqual(claimed[0].attempts, 1)
        self.assertEqual(ob.claim("w2"), [])  # sending 中别人领不到

        self.assertEqual(ob.nack(msg.id, claimed[0].lease_token, "boom"),
                         "failed")
        self.assertEqual(ob.get(msg.id).state, "failed")
        self.assertEqual(ob.claim("w1"), [])  # 退避未到期（2s）
        clock.advance(2.1)
        claimed2 = ob.claim("w1")
        self.assertEqual(claimed2[0].attempts, 2)
        self.assertTrue(ob.ack(msg.id, claimed2[0].lease_token))
        self.assertEqual(ob.get(msg.id).state, "delivered")
        self.assertEqual(ob.stats(),
                         {"queued": 0, "sending": 0, "delivered": 1,
                          "failed": 0, "dead": 0})
        self.assertEqual(set(ob.stats()), set(STATES))

    def test_dead_after_max_attempts_then_redrive(self):
        clock = FakeClock()
        ob = self.make(clock, max_attempts=2)
        msg, _ = ob.enqueue({"n": 1}, idempotency_key="dead1")
        for i in range(2):
            m = ob.claim("w1")[0]
            state = ob.nack(msg.id, m.lease_token, f"fail{i}")
            clock.advance(100)  # 越过退避
        self.assertEqual(state, "dead")
        self.assertEqual(ob.get(msg.id).state, "dead")
        self.assertEqual(ob.claim("w1"), [])  # 死信不自动再发
        # 死信重投
        self.assertEqual(ob.requeue_dead(msg.id), 1)
        revived = ob.get(msg.id)
        self.assertEqual((revived.state, revived.attempts), ("queued", 0))
        m = ob.claim("w1")[0]
        self.assertTrue(ob.ack(msg.id, m.lease_token))
        self.assertEqual(ob.get(msg.id).state, "delivered")
        self.assertEqual(ob.requeue_dead(), 0)  # 没死信时重投 0

    def test_lease_expiry_reclaim_and_fencing(self):
        clock = FakeClock()
        ob = self.make(clock, max_attempts=3)
        msg, _ = ob.enqueue({"n": 2}, idempotency_key="lease1")
        m1 = ob.claim("worker-dead")[0]  # 领了不 ack（模拟崩了）
        clock.advance(31)                # 租约 30s 过期
        out = ob.reclaim_expired()
        self.assertEqual(out, {"reclaimed": 1, "to_failed": 1, "to_dead": 0})
        self.assertEqual(ob.get(msg.id).state, "failed")
        # 旧 worker 迟到 ack 必须被 fencing 拒绝
        self.assertFalse(ob.ack(msg.id, m1.lease_token))
        clock.advance(100)  # 越过回收退避
        m2 = ob.claim("worker-new")[0]
        self.assertNotEqual(m2.lease_token, m1.lease_token)
        self.assertFalse(ob.ack(msg.id, m1.lease_token))  # 旧 token 仍无效
        self.assertTrue(ob.ack(msg.id, m2.lease_token))
        self.assertEqual(ob.get(msg.id).state, "delivered")

    def test_lease_expiry_at_max_attempts_goes_dead(self):
        clock = FakeClock()
        ob = self.make(clock, max_attempts=1)
        msg, _ = ob.enqueue({"n": 3})
        ob.claim("w1")
        clock.advance(31)
        out = ob.reclaim_expired()
        self.assertEqual(out["to_dead"], 1)
        self.assertEqual(ob.get(msg.id).state, "dead")

    def test_extend_lease_prevents_reclaim(self):
        clock = FakeClock()
        ob = self.make(clock)
        msg, _ = ob.enqueue({"n": 4})
        m = ob.claim("w1")[0]
        clock.advance(20)
        self.assertTrue(ob.extend_lease(msg.id, m.lease_token, 30))
        clock.advance(20)  # 距首次领取 40s，但续租后租约未过期
        self.assertEqual(ob.reclaim_expired()["reclaimed"], 0)
        self.assertTrue(ob.ack(msg.id, m.lease_token))

    def test_idempotency_key_no_duplicate(self):
        clock = FakeClock()
        ob = self.make(clock)
        a, ca = ob.enqueue({"v": 1}, idempotency_key="dup")
        b, cb = ob.enqueue({"v": 999}, idempotency_key="dup")
        self.assertTrue(ca)
        self.assertFalse(cb)
        self.assertEqual(a.id, b.id)
        self.assertEqual(ob.get(a.id).payload, {"v": 1})  # 不覆盖
        self.assertEqual(sum(ob.stats().values()), 1)
        # 已 delivered 后同键再入队也不重发
        m = ob.claim("w1")[0]
        ob.ack(a.id, m.lease_token)
        c, cc = ob.enqueue({"v": 1}, idempotency_key="dup")
        self.assertFalse(cc)
        self.assertEqual(c.state, "delivered")
        self.assertEqual(ob.claim("w1"), [])

    def test_backoff_exponential_capped(self):
        ob = self.make(FakeClock())
        self.assertEqual([ob.backoff_for(i) for i in (1, 2, 3, 4, 5)],
                         [2.0, 4.0, 8.0, 10.0, 10.0])

    def test_concurrent_claim_only_one_wins(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "outbox.db")
            seed = Outbox(path)
            msg, _ = seed.enqueue({"n": 5}, idempotency_key="race")
            seed.close()
            boxes = [Outbox(path), Outbox(path)]
            barrier = threading.Barrier(2)
            results = []

            def grab(ob, name):
                barrier.wait()
                results.append((name, [m.id for m in ob.claim(name)]))

            ts = [threading.Thread(target=grab, args=(boxes[i], f"w{i}"))
                  for i in range(2)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            won = [r for r in results if r[1] == [msg.id]]
            lost = [r for r in results if r[1] == []]
            self.assertEqual((len(won), len(lost)), (1, 1), results)
            [b.close() for b in boxes]

    def test_persistence_across_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "outbox.db")
            ob = Outbox(path)
            msg, _ = ob.enqueue({"keep": True}, idempotency_key="persist")
            m = ob.claim("w1")[0]
            ob.nack(msg.id, m.lease_token, "net down")
            ob.close()
            ob2 = Outbox(path)
            got = ob2.get(msg.id)
            self.assertEqual(got.state, "failed")
            self.assertEqual(got.payload, {"keep": True})
            self.assertEqual(got.last_error, "net down")
            ob2.close()

    def test_deliver_once_handler_paths(self):
        clock = FakeClock()
        ob = self.make(clock, max_attempts=1)
        ok, _ = ob.enqueue({"ok": 1})
        bad, _ = ob.enqueue({"bad": 1})
        self.assertTrue(ob.deliver_once(lambda m: None))
        self.assertEqual(ob.get(ok.id).state, "delivered")

        def boom(m):
            raise RuntimeError("send failed")
        self.assertTrue(ob.deliver_once(boom))
        self.assertEqual(ob.get(bad.id).state, "dead")  # max=1 直接死信
        self.assertFalse(ob.deliver_once(lambda m: None))  # 没活了


class TestHostHardening(unittest.TestCase):
    """刑部条件 6：--host 只许 127.0.0.1；载荷 stat 预检超限不全读。"""

    def test_host_only_127(self):
        for bad in ("::1", "localhost", "0.0.0.0", ""):
            with self.assertRaises(ValueError, msg=bad):
                SSEServer(bad, 0, watch={}, host_files={})

    def _sparse(self, path, size):
        with open(path, "wb") as f:
            f.truncate(size)  # 稀疏文件：stat 大、真读是零字节流

    def test_payload_oversize_stat_precheck_no_read(self):
        import builtins
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            feed = os.path.join(d, "feed.json")
            self._sparse(feed, FAST_MAX_BYTES + 1)
            host = HostFiles({"feed": feed})
            real_open = builtins.open
            opened = []

            def counting_open(path, *a, **kw):
                opened.append(str(path))
                return real_open(path, *a, **kw)

            with mock.patch("builtins.open", counting_open):
                code, body = host.payload("fast")
            self.assertEqual(code, 413)
            self.assertEqual(body["oversize"], ["feed"])
            self.assertEqual(body["bytes"], FAST_MAX_BYTES + 1)
            self.assertEqual(opened, [], "超限预检不许读任何字段文件")

    def test_payload_sum_oversize_stat_precheck_no_read(self):
        import builtins
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            paths = {}
            for field in ("feed", "sessions"):
                p = os.path.join(d, f"{field}.json")
                self._sparse(p, FAST_MAX_BYTES // 2 + 1024)
                paths[field] = p
            host = HostFiles(paths)
            with mock.patch("builtins.open",
                            side_effect=AssertionError("不许读内容")):
                code, body = host.payload("fast")
            self.assertEqual(code, 413)
            self.assertEqual(body["oversize"], [])  # 单字段未超、合计超
            self.assertGreater(body["bytes"], FAST_MAX_BYTES)

    def test_meta_oversize_field_not_read(self):
        import builtins
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            feed = os.path.join(d, "feed.json")
            self._sparse(feed, FAST_MAX_BYTES + 1)
            sessions = os.path.join(d, "sessions.json")
            write_json(sessions, {"generatedAt": "2026-12-19T00:00:00Z", "demo": True}  # 示例 fixture)
            host = HostFiles({"feed": feed, "sessions": sessions})
            real_open = builtins.open
            opened = []

            def counting_open(path, *a, **kw):
                opened.append(str(path))
                return real_open(path, *a, **kw)

            with mock.patch("builtins.open", counting_open):
                meta = host.meta()
            self.assertIn("feed", meta["torn"])
            self.assertIn("feed", meta["oversize"])
            self.assertIn("sessions", meta["fast"])
            self.assertNotIn(feed, opened, "meta 超限字段不许读内容")


if __name__ == "__main__":
    unittest.main(verbosity=2)
