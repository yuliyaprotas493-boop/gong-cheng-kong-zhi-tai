#!/usr/bin/env python3
"""test_send_outbox.py — 发送走 outbox 五态接线真测 (临时队列/DB, 假 adapter)。

覆盖: enqueue 幂等键重复不重发 / claim->ack delivered 且回复落队列 /
失败 nack failed+退避未到期不 claim / 达上限 dead / requeue-dead 重投成功 /
watchdog 积压排除 dead 与退避未到期。
真模型投递另跑 queue_bridge 真消息 (见回报), 本文件不调模型不花钱。
跑: python3 -m unittest test_send_outbox -v
"""
import json, os, sys, tempfile, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRIDGE_DIR = HERE.parent / "console-attack-20261214"
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(BRIDGE_DIR))


class BridgeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        os.environ.update(OUTBOX_DB=str(d / "outbox.db"),
                          OUTBOX_LIVE=str(d / "outbox-live.json"),
                          OUTBOX_MAX_ATTEMPTS="2", OUTBOX_BACKOFF_BASE="0.2",
                          OUTBOX_BACKOFF_CAP="1", OUTBOX_LEASE_SEC="30")
        for mod in ("send_outbox", "queue_bridge"):
            sys.modules.pop(mod, None)
        import queue_bridge, send_outbox
        self.qb, self.so = queue_bridge, send_outbox
        self.queue = d / "messages.jsonl"
        self.queue.write_text("", encoding="utf-8")
        self.calls = []
        self.fail = False
        def fake_ask(member, q, kind=None, extra=None):
            self.calls.append((member, q))
            if self.fail:
                return {"ok": False, "reply": "", "error": "boom", "id": "x1",
                        "duration_s": 0.01}
            return {"ok": True, "reply": "收到", "error": "", "id": "x2",
                    "duration_s": 0.01}
        self.qb.adapter.ask = fake_ask
        self.qb.LOG = str(d / "bridge-log.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def add_msg(self, mid, text="@gemini 你好"):
        row = {"id": mid, "to": "Gemini", "from": "绽", "text": text,
               "reply_to": None, "ts": "2026-12-15T00:00:00Z", "delivered": False}
        with open(self.queue, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    def run_bridge(self):
        argv = sys.argv
        sys.argv = ["queue_bridge.py", "--queue", str(self.queue)]
        try:
            return self.qb.main()
        finally:
            sys.argv = argv

    def rows(self):
        return [json.loads(l) for l in self.queue.read_text().splitlines() if l.strip()]

    def live(self):
        return json.loads(Path(os.environ["OUTBOX_LIVE"]).read_text())

    def test_delivered_and_dup_key_no_resend(self):
        self.add_msg("m1")
        self.assertEqual(self.run_bridge(), 0)
        self.assertEqual(len(self.calls), 1)
        rows = self.rows()
        self.assertTrue(rows[0]["delivered"])
        self.assertEqual(rows[1]["reply_to"], "m1")
        self.assertEqual(self.live()["counts"]["delivered"], 1)
        self.assertEqual(self.live()["items"][0]["state"], "delivered")
        # 同 queue id 再入队 (模拟重复发送入口调用): 既有行, 不新建不重发
        ob = self.so.open_outbox()
        m, created = self.so.enqueue_message(ob, rows[0], "gemini", "你好")
        self.assertFalse(created); self.assertEqual(m.state, "delivered")
        self.assertIsNone(self.so.dispatch_one(
            ob, lambda p: self.calls.append(("again", ""))))
        ob.close()
        self.assertEqual(len(self.calls), 1)
        self.run_bridge()  # 队列已 delivered, 再跑也不重发
        self.assertEqual(len(self.calls), 1)

    def test_failed_backoff_dead_requeue(self):
        self.fail = True
        self.add_msg("m2")
        self.run_bridge()
        item = self.live()["items"][0]
        self.assertEqual((item["state"], item["attempts"]), ("failed", 1))
        self.assertFalse(self.rows()[0]["delivered"])  # 失败不标 delivered
        self.run_bridge()  # 退避未到期: 不 claim、不重调模型
        self.assertEqual(len(self.calls), 1)
        time.sleep(0.45)  # 退避 0.2*jitter 到期
        self.run_bridge()  # 第 2 次达上限 -> dead
        item = self.live()["items"][0]
        self.assertEqual((item["state"], item["attempts"]), ("dead", 2))
        self.assertEqual(len(self.calls), 2)
        self.run_bridge()  # dead 不自动重发
        self.assertEqual(len(self.calls), 2)
        # 死信重投 + 恢复成功
        ob = self.so.open_outbox()
        self.assertEqual(self.so.requeue_dead(ob, item["outboxId"]), 1)
        ob.close()
        self.assertEqual(self.live()["items"][0]["state"], "queued")
        self.fail = False
        self.run_bridge()
        item = self.live()["items"][0]
        self.assertEqual((item["state"], item["attempts"]), ("delivered", 1))
        self.assertTrue(self.rows()[0]["delivered"])
        self.assertEqual(self.rows()[1]["reply_to"], "m2")

    def test_watchdog_backlog_excludes_dead_and_backoff(self):
        import watchdog
        old_q, old_live = watchdog.QUEUE, watchdog.OUTBOX_LIVE
        watchdog.QUEUE = self.queue
        watchdog.OUTBOX_LIVE = Path(os.environ["OUTBOX_LIVE"])
        try:
            self.fail = True
            self.add_msg("m3")
            self.run_bridge()  # failed 退避中
            self.assertEqual(watchdog.queue_backlog()[0], 0)
            time.sleep(0.45)
            self.assertEqual(watchdog.queue_backlog()[0], 1)  # 到期算积压
            self.run_bridge()  # dead
            self.assertEqual(watchdog.queue_backlog()[0], 0)
            _, counts = watchdog.outbox_by_queue_id()
            self.assertEqual(counts.get("dead"), 1)
        finally:
            watchdog.QUEUE, watchdog.OUTBOX_LIVE = old_q, old_live


if __name__ == "__main__":
    unittest.main(verbosity=2)
