#!/usr/bin/env python3
"""WebRTC 局域网先通：标准库 HTTP 长轮询信令 + 配对码 + 数据通道消息格式。

借力与许可证（只用 Apache/MIT/BSD）：
  - PeerJS（MIT）：浏览器端数据通道封装，页面片段见 webrtc_peerjs.html；
    它需要一个 PeerServer 做信令 broker，局域网离线时把 peerjs.min.js
    下载到本地 vendor/ 再引用，不要依赖公网 CDN。
  - coturn（BSD）：跨 NAT 时的 TURN 中继，后续部署；局域网直连不需要，
    本模块只预留 ICE 配置注入（环境变量），未配时明标未配、不假装有中继。
  - 本信令服务只用 Python 标准库，零依赖：同局域网两台设备先靠它交换
    offer/answer/ICE，之后数据走 WebRTC 数据通道直连，不经本服务。

流程：主机 POST /api/room 拿配对码 -> 客机 POST /api/join {code} ->
双方 POST /api/signal 发 offer/answer/ice -> GET /api/poll 长轮询收对方信令。
每间房 2 人、配对码 10 分钟过期、每人一个随机 token，错 token 一律 403。

数据通道消息格式（PeerJS conn.send / 原生 RTCDataChannel 共用）：
    {"v":1,"id":"<hex>","type":"chat|control|ping|pong|file-meta","ts":<ms>,"payload":{...}}
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import secrets
import string
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOM_TTL_SEC = 600
SIGNAL_TYPES = ("offer", "answer", "ice", "bye")
DC_TYPES = ("chat", "control", "ping", "pong", "file-meta")
_HERE = Path(__file__).resolve().parent


# ---------- 配对码 / 消息格式（离线可测） ----------

def generate_pairing_code() -> str:
    """8 位易读配对码 XXXX-XXXX，去掉易混字符 0/O/1/I/L。"""
    alphabet = "".join(c for c in string.ascii_uppercase + string.digits
                       if c not in "01OIL")
    raw = "".join(secrets.choice(alphabet) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_code(code: str) -> str:
    return str(code or "").strip().upper().replace(" ", "")


def make_dc_message(msg_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if msg_type not in DC_TYPES:
        raise ValueError(f"数据通道 type 须为 {DC_TYPES}")
    return {"v": 1, "id": uuid.uuid4().hex[:16], "type": msg_type,
            "ts": int(time.time() * 1000), "payload": payload or {}}


def parse_dc_message(raw: Any) -> dict[str, Any]:
    """校验并归一化一条数据通道消息；不合法抛 ValueError。"""
    data = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    if not isinstance(data, dict) or data.get("v") != 1:
        raise ValueError("数据通道消息须为 {v:1,...}")
    if data.get("type") not in DC_TYPES:
        raise ValueError(f"数据通道 type 须为 {DC_TYPES}")
    if not isinstance(data.get("payload", {}), dict):
        raise ValueError("payload 须为对象")
    return {"v": 1, "id": str(data.get("id") or uuid.uuid4().hex[:16]),
            "type": data["type"], "ts": int(data.get("ts") or 0),
            "payload": data.get("payload") or {}}


def validate_signal(signal: dict[str, Any]) -> dict[str, Any]:
    """校验信令：offer/answer 必须带 sdp，ice 必须带 candidate。"""
    if not isinstance(signal, dict) or signal.get("type") not in SIGNAL_TYPES:
        raise ValueError(f"信令 type 须为 {SIGNAL_TYPES}")
    payload = signal.get("payload") or {}
    if signal["type"] in ("offer", "answer") and not payload.get("sdp"):
        raise ValueError(f"{signal['type']} 必须带 payload.sdp")
    if signal["type"] == "ice" and not payload.get("candidate"):
        raise ValueError("ice 必须带 payload.candidate")
    return {"type": signal["type"], "payload": payload}


def ice_servers() -> dict[str, Any]:
    """ICE 配置：局域网 host 候选直连默认够用；coturn 未配明标未配。

    配 coturn（BSD）时经环境变量注入，不写进代码：
    TURN_URL=turn:host:3478 TURN_USERNAME=... TURN_CREDENTIAL=...
    可选 STUN_URL=stun:host:3478。
    """
    servers: list[dict[str, Any]] = []
    if os.environ.get("STUN_URL"):
        servers.append({"urls": os.environ["STUN_URL"]})
    turn = os.environ.get("TURN_URL", "")
    if turn:
        servers.append({"urls": turn,
                        "username": os.environ.get("TURN_USERNAME", ""),
                        "credential": os.environ.get("TURN_CREDENTIAL", "")})
    return {"iceServers": servers,
            "turn_state": "已配coturn" if turn else "未配coturn（局域网直连不需要，跨网再配）",
            "lan_direct": True}


# ---------- 信令房间 ----------

class Room:
    def __init__(self, code: str):
        self.code = code
        self.created = time.time()
        self.peers: dict[str, dict[str, Any]] = {}  # peer_id -> {token, role, queue}

    def expired(self) -> bool:
        return time.time() - self.created > ROOM_TTL_SEC

    def add_peer(self, role: str) -> dict[str, str]:
        peer_id, token = uuid.uuid4().hex[:12], secrets.token_urlsafe(24)
        self.peers[peer_id] = {"token": token, "role": role, "queue": queue.Queue()}
        return {"code": self.code, "peer_id": peer_id, "token": token, "role": role}

    def auth(self, peer_id: str, token: str) -> bool:
        peer = self.peers.get(peer_id or "")
        return bool(peer) and secrets.compare_digest(peer["token"], token or "")

    def relay(self, from_peer: str, signal: dict[str, Any]) -> int:
        sent = 0
        for pid, peer in self.peers.items():
            if pid != from_peer:
                peer["queue"].put({"from": from_peer, **signal})
                sent += 1
        return sent


class Signaling:
    def __init__(self):
        self.rooms: dict[str, Room] = {}
        self.lock = threading.Lock()

    def _gc(self) -> None:
        for code in [c for c, r in self.rooms.items() if r.expired()]:
            del self.rooms[code]

    def create_room(self) -> dict[str, str]:
        with self.lock:
            self._gc()
            code = generate_pairing_code()
            while code in self.rooms:
                code = generate_pairing_code()
            room = Room(code)
            self.rooms[code] = room
            return room.add_peer("host")

    def join_room(self, code: str) -> dict[str, str]:
        with self.lock:
            self._gc()
            room = self.rooms.get(normalize_code(code))
            if room is None:
                raise KeyError("配对码不存在或已过期")
            if len(room.peers) >= 2:
                raise ValueError("房间已满（2 人）")
            return room.add_peer("guest")

    def room_for(self, code: str, peer_id: str, token: str) -> Room:
        with self.lock:
            self._gc()
            room = self.rooms.get(normalize_code(code))
        if room is None:
            raise KeyError("配对码不存在或已过期")
        if not room.auth(peer_id, token):
            raise PermissionError("token 不对")
        return room


# ---------- HTTP 服务（标准库） ----------

def make_handler(sig: Signaling):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # 静默，不刷日志
            pass

        def _json(self, code: int, obj: Any) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except Exception:  # noqa: BLE001
                return {}

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/api/health":
                    self._json(200, {"ok": True, "service": "webrtc-lan-signaling",
                                     "rooms": len(sig.rooms), **ice_servers()})
                elif u.path == "/api/ice":
                    self._json(200, ice_servers())
                elif u.path == "/api/poll":
                    room = sig.room_for(q.get("code", ""), q.get("peer_id", ""),
                                        q.get("token", ""))
                    timeout = min(float(q.get("timeout", 25)), 30.0)
                    try:
                        msg = room.peers[q["peer_id"]]["queue"].get(timeout=timeout)
                        self._json(200, {"ok": True, "signal": msg})
                    except queue.Empty:
                        self._json(200, {"ok": True, "signal": None})
                elif u.path in ("/", "/index.html"):
                    page = _HERE / "webrtc_peerjs.html"
                    body = page.read_bytes() if page.exists() else b"webrtc_peerjs.html missing"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self._json(404, {"ok": False, "error": "not found"})
            except KeyError as e:
                self._json(404, {"ok": False, "error": str(e)})
            except PermissionError as e:
                self._json(403, {"ok": False, "error": str(e)})

        def do_POST(self):  # noqa: N802
            u = urlparse(self.path)
            data = self._body()
            try:
                if u.path == "/api/room":
                    self._json(200, {"ok": True, **sig.create_room(),
                                     "expires_in_sec": ROOM_TTL_SEC})
                elif u.path == "/api/join":
                    self._json(200, {"ok": True, **sig.join_room(data.get("code", ""))})
                elif u.path == "/api/signal":
                    room = sig.room_for(data.get("code", ""), data.get("peer_id", ""),
                                        data.get("token", ""))
                    signal = validate_signal(data.get("signal") or {})
                    delivered = room.relay(data["peer_id"], signal)
                    self._json(200, {"ok": True, "delivered": delivered})
                else:
                    self._json(404, {"ok": False, "error": "not found"})
            except KeyError as e:
                self._json(404, {"ok": False, "error": str(e)})
            except PermissionError as e:
                self._json(403, {"ok": False, "error": str(e)})
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})

    return Handler


def serve(host: str = "0.0.0.0", port: int = 8765) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(Signaling()))
    print(f"WebRTC 局域网信令: http://{host}:{server.server_address[1]}/ "
          f"（同局域网设备打开此地址，主机建房拿配对码）", flush=True)
    return server


def main() -> int:
    ap = argparse.ArgumentParser(description="WebRTC 局域网信令（标准库）")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    serve(args.host, args.port).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
