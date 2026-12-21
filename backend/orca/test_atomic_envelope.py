#!/usr/bin/env python3
"""atomic_envelope 唯一写者、单调 seq、禁假0与新鲜度隔离测试。"""
import os
import sys
from unittest import mock
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import atomic_envelope as ae  # noqa: E402


class TestAtomicEnvelope(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.t0 = datetime(2026, 12, 21, 10, 0, 0, tzinfo=ae.CST)

    def tearDown(self):
        self.td.cleanup()

    def test_single_writer_and_monotonic_seq(self):
        p = self.dir / "quota-live.json"
        d1 = ae.write_enveloped(p, {"providers": [{"id": "glm", "pct": 88}]}, writer_id="refresh", now=self.t0)
        d2 = ae.write_enveloped(p, {"providers": [{"id": "glm", "pct": 85}]}, writer_id="refresh", now=self.t0 + timedelta(seconds=30))
        self.assertEqual(d1["_envelope"]["seq"], 1)
        self.assertEqual(d2["_envelope"]["seq"], 2)
        self.assertEqual(d2["_envelope"]["ttl_sec"], 900)
        doc, st = ae.read_with_freshness(p, now=self.t0 + timedelta(seconds=60))
        self.assertTrue(st["fresh"])
        self.assertEqual(st["seq"], 2)
        self.assertEqual(doc["providers"][0]["pct"], 85)

    def test_unauthorized_writer_blocked_and_warn_mode(self):
        p = self.dir / "quota-live.json"
        with self.assertRaises(ae.WriterOwnershipError):
            ae.write_enveloped(p, {"providers": []}, writer_id="publish_web", now=self.t0)
        # warn 模式仅放行灰度观测
        d = ae.write_enveloped(p, {"providers": []}, writer_id="publish_web", now=self.t0, enforce=False)
        self.assertEqual(d["_envelope"]["seq"], 1)

    def test_backfill_cannot_overwrite_live_file(self):
        p = self.dir / "ledger-live.json"
        with self.assertRaises(ae.BackfillOverwriteError):
            ae.write_enveloped(p, {"items": []}, writer_id="console-core", mode="backfill", now=self.t0)
        # 写到独立 backfill 文件允许，但新鲜度读取必判非实时
        bp = self.dir / "ledger-backfill.json"
        ae.write_enveloped(bp, {"items": [1]}, writer_id="console-core", mode="backfill", now=self.t0)
        _, st = ae.read_with_freshness(bp, now=self.t0)
        self.assertFalse(st["fresh"])
        self.assertIn("non_live_mode", st["reason"])

    def test_write_degraded_preserves_last_good_data_no_fake_zero(self):
        p = self.dir / "quota-live.json"
        ae.write_enveloped(p, {"providers": [{"id": "glm", "pct": 76}]}, writer_id="refresh", now=self.t0)
        t1 = self.t0 + timedelta(seconds=120)
        deg = ae.write_degraded(p, writer_id="refresh", reason="upstream_503", now=t1)
        self.assertEqual(deg["providers"][0]["pct"], 76)
        self.assertFalse(deg["_envelope"]["source_ok"])
        self.assertEqual(deg["_envelope"]["last_ok_at"], self.t0.isoformat(timespec="seconds"))
        _, st = ae.read_with_freshness(p, now=t1)
        self.assertFalse(st["fresh"])
        self.assertIn("source_degraded:upstream_503", st["reason"])

    def test_fencing_seq_rejects_stale_writer(self):
        p = self.dir / "workers-live.json"
        ae.write_enveloped(p, {"workers": []}, writer_id="workers", now=self.t0)
        ae.write_enveloped(p, {"workers": ["a"]}, writer_id="workers", now=self.t0 + timedelta(seconds=10))
        with self.assertRaises(ae.FencingSeqError):
            ae.write_enveloped(p, {"workers": ["old"]}, writer_id="workers", expected_min_seq=1, now=self.t0 + timedelta(seconds=20))

    def test_ttl_expiry_detected(self):
        p = self.dir / "workers-live.json"
        ae.write_enveloped(p, {"workers": []}, writer_id="workers", now=self.t0)
        _, st = ae.read_with_freshness(p, now=self.t0 + timedelta(seconds=301))
        self.assertFalse(st["fresh"])
        self.assertIn("expired:", st["reason"])

    def test_ownership_table_covers_23_live_plus_wire(self):
        live = [k for k in ae.WRITER_OWNERSHIP if k.endswith("-live.json")]
        self.assertEqual(len(live), 23, sorted(live))
        self.assertIn("console-wire.json", ae.WRITER_OWNERSHIP)
        self.assertNotIn("wire.json", ae.WRITER_OWNERSHIP)
        for name, (owner, ttl) in ae.WRITER_OWNERSHIP.items():
            self.assertTrue(owner, name)
            self.assertLessEqual(ttl, 3600, name)

    def test_unknown_file_rejected_by_default(self):
        p = self.dir / "alarm-summary-live.json"
        with self.assertRaises(ae.WriterOwnershipError):
            ae.write_enveloped(p, {"x": 1}, writer_id="anyone", now=self.t0)
        q = self.dir / "mystery-live.json"
        with self.assertRaises(ae.UnknownLiveFileError):
            ae.write_enveloped(q, {"x": 1}, writer_id="anyone", now=self.t0)
        self.assertFalse(q.exists())

    def test_ttl_amplification_rejected(self):
        p = self.dir / "quota-live.json"
        with self.assertRaises(ae.EnvelopeError):
            ae.write_enveloped(p, {"providers": []}, writer_id="refresh",
                               ttl_sec=99999999, now=self.t0)
        with self.assertRaises(ae.EnvelopeError):
            ae.write_enveloped(p, {"providers": []}, writer_id="refresh",
                               ttl_sec=901, now=self.t0)  # 超表内默认 900
        d = ae.write_enveloped(p, {"providers": []}, writer_id="refresh",
                               ttl_sec=60, now=self.t0)  # 缩小允许
        self.assertEqual(d["_envelope"]["ttl_sec"], 60)

    def test_corrupt_prev_rejected_no_seq_reset(self):
        p = self.dir / "quota-live.json"
        ae.write_enveloped(p, {"providers": [1]}, writer_id="refresh", now=self.t0)
        p.write_text("{bad json", encoding="utf-8")
        with self.assertRaises(ae.CorruptPrevError):
            ae.write_enveloped(p, {"providers": [2]}, writer_id="refresh", now=self.t0)
        self.assertEqual(p.read_text(encoding="utf-8"), "{bad json")  # 未被重置覆写
        # 信封 seq 损坏同样拒绝
        import json as _json
        p.write_text(_json.dumps({"providers": [1], "_envelope": {
            "schema": ae.ENVELOPE_SCHEMA, "seq": "oops"}}), encoding="utf-8")
        with self.assertRaises(ae.CorruptPrevError):
            ae.write_enveloped(p, {"providers": [2]}, writer_id="refresh", now=self.t0)

    def test_production_bans_warn_and_requires_fencing(self):
        p = self.dir / "quota-live.json"
        with mock.patch.dict(os.environ, {"CONSOLE_ENV": "prod",
                                          "CONSOLE_ENVELOPE_MODE": "warn"}):
            with self.assertRaises(ae.EnvelopeError):
                ae.write_enveloped(p, {"providers": []}, writer_id="evil", now=self.t0)
            with self.assertRaises(ae.EnvelopeError):
                ae.write_enveloped(p, {"providers": []}, writer_id="evil",
                                   enforce=False, now=self.t0)
        ae.write_enveloped(p, {"providers": [1]}, writer_id="refresh", now=self.t0)
        with mock.patch.dict(os.environ, {"CONSOLE_PRODUCTION": "1"}):
            with self.assertRaises(ae.FencingSeqError):
                ae.write_enveloped(p, {"providers": [2]}, writer_id="refresh", now=self.t0)
            d = ae.write_enveloped(p, {"providers": [2]}, writer_id="refresh",
                                   expected_min_seq=1, now=self.t0)
            self.assertEqual(d["_envelope"]["seq"], 2)


if __name__ == "__main__":
    unittest.main()
