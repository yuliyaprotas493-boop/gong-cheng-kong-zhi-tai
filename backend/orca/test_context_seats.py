#!/usr/bin/env python3
"""逐席水位接线测试 (2026-12-18 水位B): 归属只认 cwd 落席位档案目录,
无归属会话按通道明标原因, 不拿同平台会话冒充, 不给 0。"""
import tempfile
import unittest
from pathlib import Path

import context_guard as cg


class SeatWaterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for seat_id, head, channel in [
            ("gongbu-2", "# Sonnet（工部二席）", "GLM-5.3连接"),
            ("muse", "# Muse（总指挥）", "Muse本体"),
            ("bingbu-1", "# 反重力（兵部一席）", "agy主号Gemini（叫用）+GLM备用"),
        ]:
            d = root / seat_id
            d.mkdir()
            (d / "BOT.md").write_text(
                f"{head}\n\n- 持续来源：{channel}\n", encoding="utf-8")
        self.root = root
        self.seats = cg.load_seats(root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_load_seats(self):
        self.assertEqual([s["seatId"] for s in self.seats],
                         ["bingbu-1", "gongbu-2", "muse"])
        self.assertEqual(self.seats[1]["name"], "Sonnet")
        self.assertEqual(self.seats[1]["channel"], "GLM-5.3连接")

    def test_cwd_attribution_only(self):
        sid, name = cg.seat_for_cwd(str(self.root / "gongbu-2" / "work"), self.seats)
        self.assertEqual((sid, name), ("gongbu-2", "Sonnet"))
        self.assertEqual(cg.seat_for_cwd("/home/demo/workspace/other", self.seats),
                         (None, None))
        self.assertEqual(cg.seat_for_cwd("", self.seats), (None, None))

    def test_known_session_gives_true_value(self):
        rows = [{"seatId": "gongbu-2", "contextTokens": 123456,
                 "windowTokens": 1000000, "usedPct": 12.35, "agent": "opencode",
                 "model": "glm-5.3", "title": "t",
                 "lastActivityAt": "2026-12-18T14:00:00Z",
                 "contextSource": "session_message assistant tokens 真数"}]
        out = {s["seatId"]: s for s in cg.build_seat_water(self.seats, rows)}
        self.assertEqual(out["gongbu-2"]["contextTokens"], 123456)
        self.assertEqual(out["gongbu-2"]["usedPct"], 12.35)
        self.assertIsNone(out["gongbu-2"]["unknownReason"])

    def test_no_session_reasons_not_zero(self):
        out = {s["seatId"]: s for s in cg.build_seat_water(self.seats, [])}
        self.assertIsNone(out["gongbu-2"]["contextTokens"])
        self.assertEqual(out["gongbu-2"]["unknownReason"], "api-shell-no-session")
        self.assertIn("没有持久会话记录", out["gongbu-2"]["reasonText"])
        self.assertEqual(out["muse"]["unknownReason"], "host-not-exposed")
        # agy 主通道优先于 GLM 备用, 不误标 API 壳
        self.assertEqual(out["bingbu-1"]["unknownReason"], "unsupported-agent")


if __name__ == "__main__":
    unittest.main()
