#!/usr/bin/env python3
"""dashboard_pilot 隔离真链路测试：seq 推进、断链 degraded、读者拒假 0。"""
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import atomic_envelope as ae  # noqa: E402
import dashboard_pilot as pilot  # noqa: E402


class TestDashboardPilot(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_seq_advance_degraded_and_reader_rejects_fake_zero(self):
        d1 = pilot.write_dashboard_live(self.dir, {"seats": 14, "working": 3})
        self.assertEqual(d1["_envelope"]["seq"], 1)
        doc, st = pilot.read_dashboard_live(self.dir)
        self.assertTrue(st["fresh"], st)
        self.assertEqual(doc["working"], 3)

        d2 = pilot.write_dashboard_live(self.dir, {"seats": 14, "working": 5},
                                        expected_min_seq=1)
        self.assertEqual(d2["_envelope"]["seq"], 2)

        # 旧写者持过期 seq 覆写被 fencing 拒
        with self.assertRaises(ae.FencingSeqError):
            pilot.write_dashboard_live(self.dir, {"seats": 0, "working": 0},
                                       expected_min_seq=1)

        # 断链：保留末次真相 working=5 标 degraded，读者拒假 0（数据置 None）
        deg = pilot.degrade_dashboard_live(self.dir, reason="upstream_down")
        self.assertEqual(deg["working"], 5)
        self.assertFalse(deg["_envelope"]["source_ok"])
        doc, st = pilot.read_dashboard_live(self.dir)
        self.assertIsNone(doc)
        self.assertFalse(st["fresh"])
        self.assertIn("source_degraded", st["reason"])


if __name__ == "__main__":
    unittest.main()
