#!/usr/bin/env python3
"""飞书待绑诚实性 + WebRTC 局域网信令回环真测。跑：python3 test_feishu_webrtc.py"""
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

import feishu_bridge as fb
import webrtc_lan as wl


class FeishuTest(unittest.TestCase):
    def test_no_credentials_is_pending_not_fake(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            st = fb.status()
            self.assertEqual(st["state"], "待绑")
            self.assertFalse(st["connected"])
            self.assertIn("FEISHU_APP_ID", st["missing_env"])
            r = fb.send_notification("测试通知")
            self.assertFalse(r["ok"])
            self.assertFalse(r["sent"])
            self.assertEqual(r["state"], "待绑")
            self.assertFalse(fb.start_long_connection()["connected"])

    def test_offline_message_construction(self):
        m = fb.build_text_message("控制台有新待定", receive_id="ou_test")
        self.assertEqual(m["msg_type"], "text")
        self.assertEqual(json.loads(m["content"]), {"text": "控制台有新待定"})
        card = fb.build_card_message("待我定", "**一条**", receive_id="oc_test",
                                     receive_id_type="chat_id")
        self.assertEqual(card["msg_type"], "interactive")
        self.assertIn("待我定", json.loads(card["content"])["header"]["title"]["content"])
        with mock.patch.dict(os.environ, {}, clear=True):
            dry = fb.send_notification("预览", dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["state"], "待绑")  # 预览也不冒充已绑
        with self.assertRaises(ValueError):
            fb.build_text_message("  ")
        with self.assertRaises(ValueError):
            fb.build_text_message("x", receive_id_type="bogus")

    def test_parse_incoming_and_binding_steps(self):
        ev = {"event": {"message": {"message_id": "om_1", "chat_id": "oc_1",
                                    "chat_type": "p2p", "message_type": "text",
                                    "body": {"content": json.dumps({"text": "在吗"})}},
                        "sender": {"sender_id": {"open_id": "ou_1"},
                                   "sender_type": "user"}}}
        p = fb.parse_incoming_event(ev)
        self.assertEqual((p["text"], p["sender_open_id"], p["chat_id"]),
                         ("在吗", "ou_1", "oc_1"))
        steps = "\n".join(fb.BINDING_STEPS)
        for kw in ("扫码", "长连接", "只提交一次审批", "FEISHU_APP_SECRET", "lark-oapi"):
            self.assertIn(kw, steps)


class WebRtcFormatTest(unittest.TestCase):
    def test_pairing_code_and_dc_message(self):
        code = wl.generate_pairing_code()
        self.assertRegex(code, r"^[A-Z2-9]{4}-[A-Z2-9]{4}$")
        self.assertFalse(set(code) & set("01OIL"))
        m = wl.make_dc_message("chat", {"text": "hi"})
        self.assertEqual(wl.parse_dc_message(json.dumps(m)), m)
        with self.assertRaises(ValueError):
            wl.parse_dc_message({"v": 1, "type": "bogus", "payload": {}})
        with self.assertRaises(ValueError):
            wl.validate_signal({"type": "offer", "payload": {}})
        self.assertEqual(wl.validate_signal(
            {"type": "ice", "payload": {"candidate": "candidate:1"}})["type"], "ice")
        with mock.patch.dict(os.environ, {}, clear=True):
            ice = wl.ice_servers()
            self.assertIn("未配coturn", ice["turn_state"])
            self.assertTrue(ice["lan_direct"])


class WebRtcLoopbackTest(unittest.TestCase):
    """真起信令服务在 127.0.0.1 随机端口，两端完整交换 offer/answer/ice。"""

    @classmethod
    def setUpClass(cls):
        cls.server = wl.serve("127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, path, body=None):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"},
            method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def poll(self, peer):
        q = (f"/api/poll?code={peer['code']}&peer_id={peer['peer_id']}"
             f"&token={peer['token']}&timeout=5")
        return self.call(q)

    def signal(self, peer, sig):
        return self.call("/api/signal", {"code": peer["code"],
                                         "peer_id": peer["peer_id"],
                                         "token": peer["token"], "signal": sig})

    def test_full_signaling_exchange(self):
        self.assertEqual(self.call("/api/health")[1]["ok"], True)
        _, host = self.call("/api/room", {})
        self.assertEqual(host["role"], "host")
        _, guest = self.call("/api/join", {"code": host["code"].lower()})
        self.assertEqual(guest["role"], "guest")
        # 房间满 / 错码 / 错 token
        self.assertEqual(self.call("/api/join", {"code": host["code"]})[0], 400)
        self.assertEqual(self.call("/api/join", {"code": "ZZZZ-ZZZZ"})[0], 404)
        bad = dict(host, token="wrong")
        self.assertEqual(self.signal(bad, {"type": "bye", "payload": {}})[0], 403)
        # offer -> guest, answer -> host, ice 双向
        self.assertEqual(self.signal(host, {"type": "offer",
                                            "payload": {"sdp": "v=0 host"}})[1]["delivered"], 1)
        _, got = self.poll(guest)
        self.assertEqual(got["signal"]["type"], "offer")
        self.assertEqual(got["signal"]["payload"]["sdp"], "v=0 host")
        self.signal(guest, {"type": "answer", "payload": {"sdp": "v=0 guest"}})
        self.assertEqual(self.poll(host)[1]["signal"]["type"], "answer")
        self.signal(host, {"type": "ice", "payload": {"candidate": "candidate:host"}})
        self.signal(guest, {"type": "ice", "payload": {"candidate": "candidate:guest"}})
        self.assertEqual(self.poll(guest)[1]["signal"]["payload"]["candidate"],
                         "candidate:host")
        self.assertEqual(self.poll(host)[1]["signal"]["payload"]["candidate"],
                         "candidate:guest")
        # 无 sdp 的 offer 被拒
        self.assertEqual(self.signal(host, {"type": "offer", "payload": {}})[0], 400)
        # 页面片段可取
        with urllib.request.urlopen(self.base + "/", timeout=5) as r:
            page = r.read().decode()
        self.assertIn("RTCPeerConnection", page)
        self.assertIn("PeerJS", page)


if __name__ == "__main__":
    unittest.main(verbosity=2)
