#!/usr/bin/env python3
"""ensure_watch 自测:临时构造行,不碰真 jsonl。跑:python3 scripts/test_ensure_watch.py"""
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ensure_watch import evaluate  # noqa: E402

NOW = datetime(2026, 12, 19, 11, 25, tzinfo=timezone.utc)  # 19:25 CST


def line(at, ok=True):
    return json.dumps({"mode": "ensure", "at": at, "ok": ok})


class EnsureWatchTest(unittest.TestCase):
    def test_normal_exactly_one_each(self):
        out = evaluate([line("2026-12-19T11:01:58Z"),
                        line("2026-12-19T11:16:58Z")], NOW, anchor_count=2)
        self.assertFalse(out["alarm"])
        self.assertEqual([a["offset_sec"] for a in out["anchors"]], [[6.0], [6.0]])

    def test_broken_line_alarms_with_remedy(self):
        out = evaluate([line("2026-12-19T11:01:58Z")], NOW, anchor_count=2)
        self.assertTrue(out["alarm"])
        self.assertIn("断行/跳步", out["anchors"][1]["verdict"])
        self.assertIn("cron.update", out["remedy"])

    def test_duplicate_alarms(self):
        out = evaluate([line("2026-12-19T11:01:58Z"),
                        line("2026-12-19T11:16:58Z"),
                        line("2026-12-19T11:17:10Z")], NOW, anchor_count=2)
        self.assertTrue(out["alarm"])

    def test_pending_within_grace_no_alarm(self):
        now = datetime(2026, 12, 19, 11, 18, tzinfo=timezone.utc)
        out = evaluate([line("2026-12-19T11:01:58Z")], now, anchor_count=2)
        self.assertFalse(out["alarm"])
        self.assertIn("pending", out["anchors"][1]["verdict"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
