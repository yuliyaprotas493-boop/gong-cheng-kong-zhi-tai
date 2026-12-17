#!/usr/bin/env python3
"""sse_server.py — AG-UI 词表 SSE 推送，替掉前端 20 秒轮询（纯标准库）。

借鉴：AG-UI 协议 (MIT) 事件词表——STATE_SNAPSHOT / STATE_DELTA /
CUSTOM / RUN_ERROR 等命名与语义；不引其 SDK。传输是标准 SSE
(text/event-stream)，浏览器 EventSource 原生支持自动重连 +
Last-Event-ID 续传，零前端依赖。

机制：
  - 每事件带单调递增 seq，SSE `id:` 行即 seq。环形缓冲保留最近 N 条。
  - 断线重连带 Last-Event-ID：只补发 seq > 该值的事件，不重不漏。
  - 若 Last-Event-ID 已被环形缓冲淘汰（gap）：先发 CUSTOM
    {name:"resync_required"}，再逐通道发 STATE_SNAPSHOT 全量，
    客户端以快照为准——不假装续上了。
  - 无 Last-Event-ID 的新连接：逐通道 STATE_SNAPSHOT，再实时增量。
  - 通道变化发 STATE_DELTA，delta 是 JSON Patch (RFC 6902 子集
    add/remove/replace)；patch 过大（>200 ops）自动降级全量快照，
    避免增量比全量还大。客户端不会 patch 也能用：每条 DELTA 同时
    带 changedKeys，收到就去拉 /snapshot?channel= 亦可（但那又变轮询，
    推荐直接 apply patch，十几行）。
  - heartbeat：SSE 注释行 `: heartbeat`，EventSource 忽略，
    但能让代理/手机网络不掐空闲连接，也方便真测探活。
  - 服务端内部以 poll_interval（默认 0.5s）stat+hash 盯 live JSON 文件；
    这是本机文件系统检查，不是网络轮询，前端零轮询、变化即达。
    也可以 POST /publish（仅 loopback）主动推，不等文件变化。

通道默认对应控制台四个 live 文件：
  sessions=sessions-live.json quota=quota-live.json
  health=health-live.json    context=context-live.json

用法：
  python3 sse_server.py [--host 127.0.0.1] [--port 8765]
                        [--heartbeat 15] [--poll-interval 0.5]
                        [--watch channel=path ...]
前端：
  const es = new EventSource('/events');           // 或 ?channels=sessions,quota
  es.addEventListener('STATE_SNAPSHOT', e => applySnapshot(JSON.parse(e.data)));
  es.addEventListener('STATE_DELTA',    e => applyPatch(JSON.parse(e.data)));
  // 断线重连浏览器自动带 Last-Event-ID，无需手写。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

# AG-UI 事件词表（用到的子集，命名照搬其语义）
EV_SNAPSHOT = "STATE_SNAPSHOT"   # 通道全量状态
EV_DELTA = "STATE_DELTA"         # 通道增量，delta=JSON Patch ops
EV_CUSTOM = "CUSTOM"             # {name, value}，如 resync_required
EV_ERROR = "RUN_ERROR"           # 通道源文件解析失败等
DEFAULT_CHANNELS = {
    "sessions": "sessions-live.json",
    "quota": "quota-live.json",
    "health": "health-live.json",
    "context": "context-live.json",
}
MAX_PATCH_OPS = 200


# ---------- JSON Patch diff (RFC 6902 子集) ----------
def _esc(key: str) -> str:
    return str(key).replace("~", "~0").replace("/", "~1")


def json_patch_diff(old: Any, new: Any, path: str = "") -> list[dict]:
    if old == new:
        return []
    if isinstance(old, dict) and isinstance(new, dict):
        ops = []
        for k in old:
            if k not in new:
                ops.append({"op": "remove", "path": f"{path}/{_esc(k)}"})
        for k, v in new.items():
            if k not in old:
                ops.append({"op": "add", "path": f"{path}/{_esc(k)}", "value": v})
            else:
                ops += json_patch_diff(old[k], v, f"{path}/{_esc(k)}")
        return ops
    if isinstance(old, list) and isinstance(new, list):
        ops = []
        for i in range(min(len(old), len(new))):
            ops += json_patch_diff(old[i], new[i], f"{path}/{i}")
        for i in range(len(old) - 1, len(new) - 1, -1):
            ops.append({"op": "remove", "path": f"{path}/{i}"})
        for i in range(len(old), len(new)):
            ops.append({"op": "add", "path": f"{path}/{i}", "value": new[i]})
        return ops
    return [{"op": "replace", "path": path, "value": new}]


def apply_json_patch(doc: Any, ops: list[dict]) -> Any:
    """给客户端/测试用的参考实现（服务端只发 patch，不必 apply）。"""
    import copy
    doc = copy.deepcopy(doc)

    def unesc(s: str) -> str:
        return s.replace("~1", "/").replace("~0", "~")

    for op in ops:
        parts = [unesc(p) for p in op["path"].split("/")[1:]]
        if not parts:
            doc = copy.deepcopy(op.get("value"))
            continue
        parent = doc
        for p in parts[:-1]:
            parent = parent[int(p)] if isinstance(parent, list) else parent[p]
        last = parts[-1]
        if isinstance(parent, list):
            idx = len(parent) if last == "-" else int(last)
            if op["op"] == "remove":
                parent.pop(idx)
            elif op["op"] == "add":
                parent.insert(idx, copy.deepcopy(op["value"]))
            else:
                parent[idx] = copy.deepcopy(op["value"])
        else:
            if op["op"] == "remove":
                parent.pop(last, None)
            else:
                parent[last] = copy.deepcopy(op["value"])
    return doc


# ---------- 事件总线：seq + 环形缓冲 + 条件变量唤醒 ----------
class EventBus:
    def __init__(self, buffer_size: int = 1000, initial_seq: int = 0):
        self._cond = threading.Condition()
        self._buf: deque[dict] = deque(maxlen=buffer_size)
        self._seq = initial_seq
        self.last_publish_at: Optional[float] = None  # watchdog 假活判定用

    @property
    def latest_seq(self) -> int:
        with self._cond:
            return self._seq

    def publish(self, event_type: str, channel: str, data: Any) -> dict:
        with self._cond:
            self._seq += 1
            ev = {"seq": self._seq, "type": event_type, "channel": channel,
                  "ts": time.time(), "data": data}
            self.last_publish_at = ev["ts"]
            self._buf.append(ev)
            self._cond.notify_all()
            return ev

    def since(self, last_seq: int) -> tuple[list[dict], bool]:
        """返回 (seq>last_seq 的事件, 是否有 gap=中间事件已被淘汰)。"""
        with self._cond:
            if not self._buf:
                return [], last_seq != self._seq
            oldest = self._buf[0]["seq"]
            gap = last_seq < oldest - 1 or last_seq > self._seq
            return [e for e in self._buf if e["seq"] > last_seq], gap

    def wait_since(self, last_seq: int, timeout: float) -> list[dict]:
        with self._cond:
            self._cond.wait_for(lambda: self._seq > last_seq, timeout=timeout)
            return [e for e in self._buf if e["seq"] > last_seq]


# ---------- 通道状态 + 文件盯守 ----------
class ChannelStore:
    """持有各通道最新状态；文件变化 -> STATE_DELTA（或降级快照）。"""

    def __init__(self, bus: EventBus, watch: dict[str, str],
                 poll_interval: float = 0.5):
        self.bus = bus
        self.watch = dict(watch)
        self.poll_interval = poll_interval
        self._state: dict[str, Any] = {}
        self._hash: dict[str, str] = {}
        self._fingerprints: dict[str, tuple] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_scan_at: Optional[float] = None  # 盯文件线程心跳, watchdog 判假活

    def snapshot(self, channel: str) -> Any:
        with self._lock:
            return self._state.get(channel)

    def channels(self) -> list[str]:
        return list(self.watch)

    def snapshot_bundle(self, channels=None):
        """State and cursor captured under the publication lock."""
        with self._lock:
            return self.bus.latest_seq, {c: self._state.get(c) for c in (self.watch if channels is None else channels)}

    def set_state(self, channel: str, new: Any, *, publish: bool = True) -> Optional[dict]:
        """Keep state replacement and event ordering atomic across publishers."""
        with self._lock:
            old = self._state.get(channel)
            if old == new:
                return None
            self._state[channel] = new
            if not publish:
                return None
            if old is None:
                return self.bus.publish(EV_SNAPSHOT, channel, {"snapshot": new})
            ops = json_patch_diff(old, new)
            if len(ops) > MAX_PATCH_OPS:
                return self.bus.publish(EV_SNAPSHOT, channel, {"snapshot": new})
            changed = sorted({op["path"].split("/")[1] for op in ops if op["path"]})
            return self.bus.publish(EV_DELTA, channel, {"delta": ops, "changedKeys": changed})

    @staticmethod
    def _fingerprint(st):
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    def _scan_once(self):
        self.last_scan_at = time.time()
        for channel, path in self.watch.items():
            try:
                fp = self._fingerprint(os.stat(path))
                if self._fingerprints.get(channel) == fp:
                    continue
                with open(path, "rb") as f:
                    before = self._fingerprint(os.fstat(f.fileno()))
                    raw = f.read()
                    after = self._fingerprint(os.fstat(f.fileno()))
                if before != after or after != self._fingerprint(os.stat(path)):
                    continue  # concurrent file replacement or write: retry
            except FileNotFoundError:
                self._fingerprints.pop(channel, None)
                self._hash.pop(channel, None)
                self.set_state(channel, None)
                continue
            except OSError:
                self._fingerprints.pop(channel, None)
                continue
            h = hashlib.sha256(raw).hexdigest()
            if self._hash.get(channel) != h:
                try:
                    data = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    continue  # retry partial writes
                self.set_state(channel, data)
                self._hash[channel] = h
            self._fingerprints[channel] = after

    def start(self):
        self._scan_once()  # 先灌初始状态，新连接快照才有货
        # 初始灌入不该占 seq 增量语义之外的东西——set_state 首次发 SNAPSHOT
        # 进缓冲是好事：断线续传也能补到。
        def loop():
            while not self._stop.wait(self.poll_interval):
                try:
                    self._scan_once()
                except Exception:
                    pass  # 盯守线程永不死；单轮失败下轮重试
        self._thread = threading.Thread(target=loop, daemon=True,
                                        name="sse-file-watcher")
        self._thread.start()

    def stop(self):
        self._stop.set()


# ---------- HTTP / SSE ----------
def format_sse(ev: dict) -> bytes:
    payload = json.dumps({"seq": ev["seq"], "type": ev["type"],
                          "channel": ev["channel"], "ts": ev["ts"],
                          "data": ev["data"]}, ensure_ascii=False)
    event_id = ev.get("event_id", ev["seq"])
    id_line = "" if event_id is None else f"id: {event_id}\n"
    return f"{id_line}event: {ev['type']}\ndata: {payload}\n\n".encode()


class _Handler(BaseHTTPRequestHandler):
    server_version = "ConsoleSSE/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # 安静：控制台日志不刷访问行
        pass

    @property
    def app(self) -> "SSEServer":
        return self.server.app  # type: ignore[attr-defined]

    def _json(self, code: int, obj: Any):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/events", "/sse"):
            self._serve_sse(parsed)
        elif parsed.path == "/healthz":
            now = time.time()
            self._json(200, {"ok": True, "seq": self.app.bus.latest_seq,
                             "channels": self.app.store.channels(),
                             "pid": os.getpid(),
                             "startedAt": self.app.started_at,
                             "uptimeSec": round(now - self.app.started_at, 1),
                             "heartbeatSec": self.app.heartbeat,
                             "pollIntervalSec": self.app.store.poll_interval,
                             "lastScanAt": self.app.store.last_scan_at,
                             "lastPublishAt": self.app.bus.last_publish_at})
        elif parsed.path == "/snapshot":
            qs = parse_qs(parsed.query)
            ch = (qs.get("channel") or [None])[0]
            if ch:
                cursor, states = self.app.store.snapshot_bundle([ch])
                self._json(200, {"channel": ch, "snapshot": states[ch], "seq": cursor})
            else:
                cursor, states = self.app.store.snapshot_bundle()
                self._json(200, {"seq": cursor, "channels": states})
        else:
            self._json(404, {"error": "not found",
                             "routes": ["/events", "/snapshot", "/healthz"]})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/publish":
            return self._json(404, {"error": "not found"})
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            return self._json(403, {"error": "publish is loopback-only"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 16 * 1024 * 1024:
                self.close_connection = True
                return self._json(413, {"error": "publish body must be 1..16777216 bytes"})
            self.connection.settimeout(15)
            body = json.loads(self.rfile.read(n))
            channel, data = body["channel"], body["data"]
            if not isinstance(channel, str) or not channel or len(channel) > 128:
                raise ValueError("invalid channel")
        except Exception as e:
            return self._json(400, {"error": f"bad publish body: {e}"})
        ev = self.app.store.set_state(channel, data)
        self._json(200, {"published": ev is not None,
                         "seq": ev["seq"] if ev else self.app.bus.latest_seq})

    def _serve_sse(self, parsed):
        qs = parse_qs(parsed.query)
        wanted = None
        if qs.get("channels"):
            wanted = {c.strip() for c in qs["channels"][0].split(",") if c.strip()}
        last_id_raw = self.headers.get("Last-Event-ID") or (qs.get("lastEventId") or [None])[0]
        try:
            last_seq = int(last_id_raw) if last_id_raw is not None else None
        except ValueError:
            last_seq = None

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")  # 反代别攒包
        self.end_headers()
        w = self.wfile

        def send(ev: dict):
            if wanted and ev["channel"] not in wanted and ev["type"] != EV_CUSTOM:
                return
            w.write(format_sse(ev))
            w.flush()

        try:
            w.write(b"retry: 3000\n\n")
            w.flush()
            def resync(previous=None):
                cursor, states = self.app.store.snapshot_bundle()
                # Clear the browser's resume cursor before any partial bundle.
                # A disconnect during the bundle therefore starts a fresh snapshot.
                send({"seq": cursor, "event_id": "", "type": EV_CUSTOM, "channel": "", "ts": time.time(),
                      "data": {"name": "resync_required", "value": {"lastEventId": previous, "latestSeq": cursor}}})
                for ch, snap in states.items():
                    send({"seq": cursor, "event_id": None, "type": EV_SNAPSHOT, "channel": ch,
                          "ts": time.time(), "data": {"snapshot": snap}})
                # Only commit the cursor once every selected channel was sent.
                send({"seq": cursor, "type": EV_CUSTOM, "channel": "", "ts": time.time(),
                      "data": {"name": "resync_complete", "value": {"latestSeq": cursor}}})
                return cursor

            if last_seq is None:
                cursor = resync()
            else:
                events, gap = self.app.bus.since(last_seq)
                if gap:
                    cursor = resync(last_seq)
                else:
                    cursor = last_seq
                    for ev in events:
                        send(ev)
                        cursor = ev["seq"]
            while not self.app.stopping.is_set():
                self.app.bus.wait_since(cursor, timeout=self.app.heartbeat)
                events, gap = self.app.bus.since(cursor)
                if gap:
                    cursor = resync(cursor)
                    continue
                if not events:
                    w.write(f": heartbeat {int(time.time())}\n\n".encode())
                    w.flush()
                    continue
                for ev in events:
                    send(ev)
                    cursor = ev["seq"]
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # 客户端断了是常态，等它带 Last-Event-ID 回来


class SSEServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765,
                 watch: Optional[dict[str, str]] = None,
                 heartbeat: float = 15.0, poll_interval: float = 0.5,
                 buffer_size: int = 1000, base_dir: Optional[str] = None):
        base = base_dir or os.path.dirname(os.path.abspath(__file__))
        if watch is None:
            watch = {c: os.path.join(base, f) for c, f in DEFAULT_CHANNELS.items()}
        self.bus = EventBus(buffer_size=buffer_size, initial_seq=time.time_ns() // 1000)
        self.store = ChannelStore(self.bus, watch, poll_interval=poll_interval)
        self.heartbeat = heartbeat
        self.started_at = time.time()
        self.stopping = threading.Event()
        self.httpd = ThreadingHTTPServer((host, port), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.app = self  # type: ignore[attr-defined]
        self.port = self.httpd.server_address[1]
        self._thread: Optional[threading.Thread] = None

    def start(self):
        self.store.start()
        self._thread = threading.Thread(target=self.httpd.serve_forever,
                                        daemon=True, name="sse-http")
        self._thread.start()
        return self

    def stop(self):
        self.stopping.set()
        self.store.stop()
        self.httpd.shutdown()
        self.httpd.server_close()


def main():
    ap = argparse.ArgumentParser(description="控制台 SSE 推送（替 20 秒轮询）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--heartbeat", type=float, default=15.0)
    ap.add_argument("--poll-interval", type=float, default=0.5,
                    help="服务端盯文件间隔（本机 stat，非前端轮询）")
    ap.add_argument("--watch", action="append", default=[],
                    help="channel=path，可重复；给了就只盯这些")
    args = ap.parse_args()
    watch = None
    if args.watch:
        watch = {}
        for item in args.watch:
            ch, _, path = item.partition("=")
            watch[ch.strip()] = path.strip()
    srv = SSEServer(args.host, args.port, watch=watch,
                    heartbeat=args.heartbeat, poll_interval=args.poll_interval)
    srv.start()
    print(f"SSE on http://{args.host}:{srv.port}/events "
          f"channels={srv.store.channels()} heartbeat={args.heartbeat}s",
          flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()


if __name__ == "__main__":
    main()
