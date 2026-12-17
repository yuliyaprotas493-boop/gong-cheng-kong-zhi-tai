#!/usr/bin/env python3
"""test_quota_hits.py — 实时溢出侦听单测 (2026-12-17 工部, 机制一).

覆盖: 各家错误形态判定(认识的判、不认识的宁可不判、瞬时限速不误判)、
跨轮去重台账、告警卡 TTL、转写本快侦听指纹、端到端 collect 落盘。
跑: python3 -m unittest test_quota_hits -v
"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import collector


def claude_row(**kw):
    base = {"type": "assistant", "sessionId": "s1", "cwd": "/w", "timestamp": "2026-12-17T10:00:00Z",
            "uuid": "u1"}
    return {**base, **kw}


class TestKind(unittest.TestCase):
    def test_known_shapes(self):
        self.assertEqual(collector.usage_limit_kind("usage_limit_reached"), "usage_limit_reached")
        self.assertTrue(collector.usage_limit_kind("You've reached your usage limit for this billing period"))
        self.assertTrue(collector.usage_limit_kind("HTTP 429 You exceeded your current quota, check plan and billing"))
        self.assertTrue(collector.usage_limit_kind("insufficient balance, please top up"))
        self.assertTrue(collector.usage_limit_kind("本周额度已用完"))

    def test_unknown_and_transient_not_judged(self):
        self.assertIsNone(collector.usage_limit_kind("overloaded_error: server busy, retry later"))
        self.assertIsNone(collector.usage_limit_kind("429 Too Many Requests: rate limit, retry in 3s"))
        self.assertIsNone(collector.usage_limit_kind(""))
        self.assertIsNone(collector.usage_limit_kind(None))


class TestParsers(unittest.TestCase):
    def test_claude_like_hit_and_miss(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.jsonl"
            rows = [
                claude_row(),
                claude_row(uuid="e1", isApiErrorMessage=True, error="usage_limit_reached",
                           errorDetails="You've hit your weekly limit. Resets in 3h."),
                claude_row(uuid="e2", isApiErrorMessage=True, error="overloaded_error",
                           errorDetails="503 upstream busy"),
            ]
            p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            s = collector.parse_claude_like("claude-code", p)
            kinds = [h["kind"] for h in s["quotaHits"]]
            self.assertEqual(kinds, ["usage_limit_reached"])  # 只有额度形态入判, 503 不判
            self.assertEqual(s["quotaHits"][0]["uuid"], "e1")

    def test_codex_hit(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "rollout-x.jsonl"
            rows = [
                {"type": "session_meta", "timestamp": "2026-12-17T10:00:00Z",
                 "payload": {"type": "session_meta", "id": "0" * 8 + "-0000-0000-0000-000000000000", "cwd": "/w"}},
                {"type": "event_msg", "timestamp": "2026-12-17T10:01:00Z",
                 "payload": {"type": "task_complete",
                             "error": {"message": "You have reached your usage limit for this billing period"}}},
            ]
            p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            s, _ = collector.parse_codex(p)
            self.assertEqual(len(s["quotaHits"]), 1)
            self.assertIn("usage", s["quotaHits"][0]["text"].lower())

    def test_codex_ignores_task_error_without_limit(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "rollout-y.jsonl"
            rows = [
                {"type": "session_meta", "timestamp": "2026-12-17T10:00:00Z",
                 "payload": {"type": "session_meta", "id": "1" * 8 + "-0000-0000-0000-000000000000", "cwd": "/w"}},
                {"type": "event_msg", "timestamp": "2026-12-17T10:01:00Z",
                 "payload": {"type": "task_complete", "error": {"message": "stream disconnected"}}},
            ]
            p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            s, _ = collector.parse_codex(p)
            self.assertEqual(s["quotaHits"], [])


class TestLedger(unittest.TestCase):
    def test_dedup_merge_no_realert(self):
        det = [{"id": "a:s:u1", "agent": "a", "sessionId": "s", "uuid": "u1", "ts": None,
                "kind": "usage_limit_reached", "text": "reached your usage limit",
                "title": "t", "cwd": None, "model": None, "sourceFile": None}]
        doc1, new1 = collector.update_hits({}, det, 1000)
        self.assertEqual(len(new1), 1)
        doc2, new2 = collector.update_hits(doc1, det, 2000)
        self.assertEqual(new2, [])  # 同 id 不重复告警
        h = doc2["hits"][0]
        self.assertEqual(h["seenCount"], 2)
        self.assertEqual(h["firstSeenAtMs"], 1000)  # 首见时间不被覆盖

    def test_cards_ttl(self):
        det = [{"id": "a:s:u1", "agent": "a", "sessionId": "s", "uuid": "u1", "ts": None,
                "kind": "quota_exhausted", "text": "quota exceeded", "title": "活", "cwd": None,
                "model": None, "sourceFile": None}]
        doc, _ = collector.update_hits({}, det, 1000)
        self.assertEqual(len(collector.hit_cards(doc, 1000)), 1)
        old = 1000 + collector.CARD_TTL_MS + 1
        self.assertEqual(collector.hit_cards(doc, old), [])  # 过期只留台账不刷屏


class TestTails(unittest.TestCase):
    def test_tails_changed_detects_growth(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.jsonl"
            p.write_text("{}\n")
            snaps = [(str(p), p.stat().st_mtime_ns, p.stat().st_size)]
            self.assertFalse(collector.tails_changed(snaps))
            time.sleep(0.01)
            p.write_text("{}\n{}\n")
            self.assertTrue(collector.tails_changed(snaps))

    def test_tails_missing_file_no_false(self):
        self.assertFalse(collector.tails_changed([("/nonexistent/z.jsonl", 1, 1)]))


class TestCollectE2E(unittest.TestCase):
    def test_collect_writes_hits_and_cards(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as data, \
                tempfile.TemporaryDirectory() as bots:
            proj = Path(home) / ".claude/projects/w1"
            proj.mkdir(parents=True)
            botdir = Path(bots) / "taizi"
            botdir.mkdir()
            (botdir / "BOT.md").write_text("# 太子（用户沟通）\n", encoding="utf-8")
            (botdir / "MEMORY.md").write_text("# 太子 专业记忆\n", encoding="utf-8")
            rows = [
                {"type": "user", "sessionId": "sess-1", "cwd": str(botdir),
                 "timestamp": "2026-12-17T10:00:00Z", "uuid": "a",
                 "message": {"role": "user", "content": "施工"}},
                {"type": "assistant", "sessionId": "sess-1", "cwd": str(botdir), "uuid": "err1",
                 "timestamp": "2026-12-17T10:05:00Z", "isApiErrorMessage": True,
                 "error": "usage_limit_reached", "errorDetails": "weekly usage limit reached",
                 "message": {"role": "assistant", "content": []}},
            ]
            (proj / "sess-1.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            (Path(data) / "bot-quota-live.json").write_text(json.dumps(
                {"checkedAt": "x", "stale": False,
                 "seats": [{"seat": "太子", "boundProvider": "glm", "status": "auto_replaced"}],
                 "alerts": [{"seat": "太子", "from": "opencode-go", "to": "glm",
                             "reason": "周额度剩3%低于一成，自动替换到glm"}]}), encoding="utf-8")
            old_home, old_data = collector.HOME, collector.DATA
            old_inbox, old_hits, old_ledger = collector.INBOX, collector.HITS_OUT, collector.HITS_LEDGER
            old_bots = os.environ.get("CONSOLE_BOTS_DIR")
            try:
                collector.HOME, collector.DATA = Path(home), Path(data)
                collector.INBOX = Path(data) / "hook-inbox"
                collector.HITS_OUT = Path(data) / "quota-hit-live.json"
                collector.HITS_LEDGER = Path(data) / "usage-limit-hits.jsonl"
                os.environ["CONSOLE_BOTS_DIR"] = bots
                doc = collector.collect(max_age_h=168)
                hits = json.loads((Path(data) / "quota-hit-live.json").read_text(encoding="utf-8"))
                self.assertEqual(hits["schema"], "console-quota-hit/v1")
                self.assertEqual(hits["counts"]["hits"], 1)
                h = hits["hits"][0]
                self.assertEqual(h["seat"], "太子")  # cwd→席位映射生效
                self.assertIn("glm", h["switchHint"]["text"])  # 换通道提示来自 bot-quota
                cards = [w for w in doc["waitingForYou"] if w["kind"] == "usage-limit"]
                self.assertEqual(len(cards), 1)
                self.assertEqual(doc["quota"]["usageLimitHits"]["counts"]["hits"], 1)
                sess = next(s for s in doc["sessions"] if s["sessionId"] == "sess-1")
                self.assertEqual(len(sess["quotaHits"]), 1)
                # 台账落账一行
                self.assertTrue(old_ledger or collector.HITS_LEDGER.exists())
                lines = collector.HITS_LEDGER.read_text(encoding="utf-8").splitlines()
                self.assertEqual(json.loads(lines[0])["event"], "usage-limit-hit")
                # 第二轮不重复告警 (幂等)
                doc2 = collector.collect(max_age_h=168)
                hits2 = json.loads((Path(data) / "quota-hit-live.json").read_text(encoding="utf-8"))
                self.assertEqual(hits2["counts"]["newThisScan"], 0)
                self.assertEqual(hits2["hits"][0]["seenCount"], 2)
                self.assertEqual(len(lines), len(collector.HITS_LEDGER.read_text(encoding="utf-8").splitlines()))
            finally:
                collector.HOME, collector.DATA = old_home, old_data
                collector.INBOX, collector.HITS_OUT, collector.HITS_LEDGER = old_inbox, old_hits, old_ledger
                if old_bots is None:
                    os.environ.pop("CONSOLE_BOTS_DIR", None)
                else:
                    os.environ["CONSOLE_BOTS_DIR"] = old_bots


if __name__ == "__main__":
    unittest.main()
