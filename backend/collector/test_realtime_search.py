#!/usr/bin/env python3
"""realtime_search.py 单元测试：空目录、源合并、状态分类、事件尾部、陈旧 pid。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import realtime_search as rs  # noqa: E402


def write(p: Path, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


class RealtimeSearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_dir_is_honest(self):
        d = rs.collect(self.dir)
        self.assertEqual(d["schema"], rs.SCHEMA)
        self.assertEqual(d["sources"], [])
        self.assertEqual(d["events"], [])
        self.assertFalse(d["daemon"]["running"])
        self.assertEqual(d["counts"]["sources"], 0)
        self.assertEqual(d["lastCheckedAt"], "")

    def test_sources_state_merge_and_classify(self):
        write(self.dir / "sources.json", json.dumps({"sources": [
            {"name": "甲源", "url": "https://a.example/feed", "type": "feed", "interval": 600},
            {"name": "乙源", "url": "https://b.example/page", "type": "page", "interval": 300},
        ]}))
        write(self.dir / "state.json", json.dumps({
            "https://a.example/feed": {"checked": "2026-12-15T06:00:00Z", "status": "304",
                                       "items": 10, "fails": 0, "next_check_at": 1797318000},
            "https://b.example/page": {"checked": "2026-12-15T05:00:00Z", "status": "ok",
                                       "fails": 2, "last_error": "HTTP 500", "hash": "x"},
            "https://c.example/websub": {"checked": "2026-12-15T04:00:00Z", "status": "ok",
                                        "interval": 3600},
            "_seq": 7,
        }))
        d = rs.collect(self.dir, event_limit=10)
        by_url = {s["url"]: s for s in d["sources"]}
        self.assertEqual(len(d["sources"]), 3)  # 声明 2 + state 独有 1
        self.assertEqual(by_url["https://a.example/feed"]["name"], "甲源")
        self.assertEqual(by_url["https://a.example/feed"]["status"], "nochange")
        self.assertEqual(by_url["https://b.example/page"]["status"], "error")
        self.assertEqual(by_url["https://b.example/page"]["lastError"], "HTTP 500")
        self.assertEqual(by_url["https://c.example/websub"]["type"], "unknown")
        self.assertEqual(d["counts"]["noChange"], 1)
        self.assertEqual(d["counts"]["errors"], 1)
        self.assertEqual(d["counts"]["ok"], 1)
        self.assertEqual(d["seq"], 7)
        self.assertEqual(d["lastCheckedAt"], "2026-12-15T06:00:00Z")
        self.assertTrue(d["errors"])

    def test_events_tail_limit_and_bad_lines(self):
        lines = [json.dumps({"seq": i, "at": f"2026-12-15T06:0{i}:00Z", "source": "甲",
                             "kind": "new_entry", "title": f"条目{i}"}) for i in range(5)]
        lines.insert(2, "{not json")
        write(self.dir / "events.jsonl", "\n".join(lines) + "\n")
        d = rs.collect(self.dir, event_limit=2)
        self.assertEqual(len(d["events"]), 2)
        self.assertTrue(d["eventsTruncated"])
        self.assertEqual(d["events"][-1]["seq"], 4)
        self.assertEqual(d["counts"]["newEntries"], 2)
        self.assertEqual(d["eventsTotal"], 5)

    def test_page_diff_kept_and_truncated(self):
        write(self.dir / "events.jsonl", json.dumps({
            "seq": 1, "at": "2026-12-15T06:00:00Z", "source": "页面",
            "kind": "page_changed", "title": "页面变化", "diff": "x" * 9000,
        }) + "\n")
        d = rs.collect(self.dir)
        self.assertEqual(d["counts"]["pageChanges"], 1)
        self.assertEqual(len(d["events"][0]["diff"]), 4000)

    def test_stale_pid_is_not_running(self):
        write(self.dir / "realtime-watch.pid", "999999")
        d = rs.collect(self.dir)
        self.assertFalse(d["daemon"]["running"])
        self.assertEqual(d["daemon"]["pid"], 999999)

    def test_pending_and_seq_fallback(self):
        write(self.dir / "pending.json", json.dumps({"seq": 9, "events": [{"seq": 8}, {"seq": 9}]}))
        d = rs.collect(self.dir)
        self.assertEqual(d["pending"], 2)
        self.assertEqual(d["seq"], 9)

    def test_public_projection_redacts_detail(self):
        write(self.dir / "sources.json", json.dumps({"sources": [
            {"name": "https://secret.example/feed?token=abc",
             "url": "https://secret.example/feed?token=abc",
             "type": "feed", "interval": 60},
            {"name": "甲源", "url": "https://a.example/feed",
             "type": "feed", "interval": 60}]}))
        write(self.dir / "state.json", json.dumps({
            "https://secret.example/feed?token=abc": {
                "checked": "2026-12-15T06:00:00Z", "status": "ok",
                "fails": 1, "last_error": "GET /home/<user>/x failed",
                "hub": "https://hub.example/push"}}))
        write(self.dir / "events.jsonl", json.dumps({
            "seq": 1, "at": "2026-12-15T06:00:00Z", "source": "甲源",
            "source_url": "https://a.example/feed", "kind": "page_changed",
            "title": "私密标题", "link": "https://a.example/private",
            "diff": "内容片段 secret", "summary_len": 12}) + "\n")
        detail = rs.collect(self.dir)
        pub = rs.public_projection(detail)
        blob = json.dumps(pub, ensure_ascii=False)
        for leaked in ("secret.example", "token=abc", "/home/<user>",
                       "hub.example", "私密标题", "a.example/private",
                       "内容片段", "stateDir", '"pid"', '"cmd"',
                       '"url"', '"hub"', '"lastError"', '"diff"',
                       '"link"', '"title"', '"sourceUrl"'):
            self.assertNotIn(leaked, blob)
        self.assertTrue(pub["redacted"])
        self.assertEqual(pub["sources"][0]["name"], "监控源1")
        self.assertEqual(pub["sources"][1]["name"], "甲源")
        self.assertEqual(pub["events"][0]["source"], "甲源")
        self.assertEqual(pub["events"][0]["kind"], "page_changed")
        self.assertEqual(pub["counts"]["errors"], 1)
        # 明细仍完整保留在 collect 结果里 (本地鉴权读取)
        self.assertIn("secret.example", json.dumps(detail))

    def test_cli_public_out_and_detail_out_split(self):
        out = self.dir / "out" / "realtime-search-live.json"
        detail_out = self.dir / "local" / "realtime-detail.json"
        write(self.dir / "sources.json", json.dumps({"sources": [
            {"name": "甲源", "url": "https://a.example/feed",
             "type": "feed", "interval": 60}]}))
        r = subprocess.run(
            [sys.executable, str(Path(rs.__file__)), "--dir", str(self.dir),
             "--out", str(out), "--detail-out", str(detail_out)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        pub = json.loads(out.read_text(encoding="utf-8"))
        det = json.loads(detail_out.read_text(encoding="utf-8"))
        self.assertNotIn("a.example", json.dumps(pub))
        self.assertIn("a.example", json.dumps(det))
        # 明细拒绝写进 public 同源根
        r2 = subprocess.run(
            [sys.executable, str(Path(rs.__file__)), "--dir", str(self.dir),
             "--out", str(out),
             "--detail-out", str(self.dir / "public" / "d.json")],
            capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r2.returncode, 0)

    def test_cli_writes_atomic_output(self):
        out = self.dir / "out" / "realtime-search-live.json"
        write(self.dir / "sources.json", json.dumps({"sources": [
            {"name": "甲源", "url": "https://a.example/feed", "type": "feed", "interval": 60}]}))
        r = subprocess.run([sys.executable, str(Path(rs.__file__)), "--dir", str(self.dir),
                            "--out", str(out), "--events", "5"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(d["schema"], rs.SCHEMA)
        self.assertEqual(d["sources"][0]["name"], "甲源")
        self.assertFalse((Path(str(out) + ".tmp")).exists())


if __name__ == "__main__":
    unittest.main()
