"""Bounded immutable SSE replay shared between subscribers."""
from collections import deque
import json
import threading
import time
from typing import NamedTuple


def format_sse(event):
    payload = json.dumps(event, ensure_ascii=False)
    return f"id: {event['seq']}\nevent: {event['type']}\ndata: {payload}\n\n".encode("utf-8", "backslashreplace")


class Frame(NamedTuple):
    seq: int
    channel: str
    kind: str
    wire: bytes

    def event(self):
        return json.loads(self.wire.split(b"\ndata: ", 1)[1])


class EventBus:
    def __init__(self, buffer_size=1000, initial_seq=0, buffer_bytes=8 * 1024 * 1024):
        if any(type(n) is not int or n < 0 for n in (buffer_size, buffer_bytes)):
            raise ValueError("invalid replay capacity")
        self._cond = threading.Condition()
        self._buf = deque()
        self._count = buffer_size
        self._limit = buffer_bytes
        self._bytes = 0
        self._seq = initial_seq
        self.last_publish_at = None

    @property
    def latest_seq(self):
        with self._cond:
            return self._seq

    @property
    def retained_bytes(self):
        with self._cond:
            return self._bytes

    def publish(self, event_type, channel, data):
        with self._cond:
            ev = dict(seq=self._seq + 1, type=event_type, channel=channel, ts=time.time(), data=data)
            frame = Frame(ev["seq"], channel, event_type, format_sse(ev))
            self._seq = frame.seq
            self.last_publish_at = ev["ts"]
            self._buf.append(frame)
            self._bytes += len(frame.wire)
            # Even a single oversized frame advances the cursor. A reader
            # crossing this hole must reacquire authoritative snapshots.
            while len(self._buf) > self._count or self._bytes > self._limit:
                self._bytes -= len(self._buf.popleft().wire)
            self._cond.notify_all()
            return ev

    def frames(self, cursor, timeout=0, *, bounded=True):
        with self._cond:
            if cursor == self._seq and timeout:
                self._cond.wait_for(lambda: self._seq != cursor, timeout=timeout)
            if cursor == self._seq:
                return [], False
            gap = not self._buf or cursor < self._buf[0].seq - 1 or cursor > self._seq
            if bounded and gap:
                return [], True
            batch = []
            size = 0
            for frame in self._buf:
                if frame.seq <= cursor:
                    continue
                if bounded and batch and (len(batch) >= 64 or size + len(frame.wire) > 524288):
                    break
                batch.append(frame)
                size += len(frame.wire)
            return batch, gap

    def since(self, last_seq):
        frames, gap = self.frames(last_seq, bounded=False)
        return [f.event() for f in frames], gap

    def wait_since(self, last_seq, timeout):
        frames, _ = self.frames(last_seq, timeout, bounded=False)
        return [f.event() for f in frames]
