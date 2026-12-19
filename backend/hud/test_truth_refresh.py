#!/usr/bin/env python3
"""ensure_truth_fresh 分支测试 (加速前端10): 新鲜不重跑/过期无档案跳过/关开关明标。"""
import datetime
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import bot_quota as bq

NOW = datetime.datetime(2026, 12, 19, 12, 0, tzinfo=datetime.timezone.utc)


def write(d, name, doc):
    (pathlib.Path(d) / name).write_text(json.dumps(doc), encoding="utf-8")


class TruthRefresh(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        os.environ["SEAT_BINDINGS_SEATS_DIR"] = str(
            pathlib.Path(self.td.name) / "no-bots")
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SEATS_DIR", None)
        os.environ.pop("BOT_QUOTA_TRUTH_REFRESH", None)

    def seed(self, fp="fp1", recon_fp="fp1", age_sec=60):
        gen = (NOW - datetime.timedelta(seconds=age_sec)).isoformat()
        write(self.td.name, "seat-bindings.json",
              {"generatedAt": gen, "fingerprint": fp, "seats": []})
        write(self.td.name, "org-bindings-reconcile.json",
              {"schema": "org-bindings-reconcile/v1", "generatedAt": gen,
               "truthFingerprint": recon_fp, "summary": {}, "seats": []})

    def test_fresh_no_refresh(self):
        self.seed()
        r = bq.ensure_truth_fresh(self.td.name, now=NOW)
        self.assertTrue(r["ok"]); self.assertFalse(r["refreshed"])

    def test_fingerprint_mismatch_no_seats_skipped_not_overwrite(self):
        self.seed(recon_fp="old")
        before = (pathlib.Path(self.td.name) / "seat-bindings.json").read_text()
        r = bq.ensure_truth_fresh(self.td.name, now=NOW)
        self.assertFalse(r["ok"]); self.assertTrue(r["skipped"])
        self.assertIn("不一致", r["reasons"][0])
        self.assertEqual(before, (pathlib.Path(self.td.name)
                                  / "seat-bindings.json").read_text())

    def test_stale_truth_reason(self):
        self.seed(age_sec=7200)
        r = bq.ensure_truth_fresh(self.td.name, now=NOW)
        self.assertTrue(any("年龄" in x for x in r["reasons"]))

    def test_kill_switch(self):
        os.environ["BOT_QUOTA_TRUTH_REFRESH"] = "0"
        self.addCleanup(os.environ.pop, "BOT_QUOTA_TRUTH_REFRESH", None)
        r = bq.ensure_truth_fresh(self.td.name, now=NOW)
        self.assertTrue(r["skipped"])




class TruthRefreshRework(unittest.TestCase):
    """刑部条件1-3 回归: 崩投影/垃圾目录/成功刷新/flock。"""
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = pathlib.Path(self.td.name)
        os.environ.pop("BOT_QUOTA_TRUTH_REFRESH", None)

    def test_data_dir_is_file_error_not_crash(self):
        seats = self.root / "bots" / "muse"; seats.mkdir(parents=True)
        (seats / "INSTRUCTION.md").write_text("x")
        os.environ["SEAT_BINDINGS_SEATS_DIR"] = str(self.root / "bots")
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SEATS_DIR", None)
        f = self.root / "afile"; f.write_text("x")
        r = bq.ensure_truth_fresh(f, now=NOW)
        self.assertFalse(r["ok"]); self.assertIn("error", r)

    def test_garbage_seats_dir_skipped(self):
        seats = self.root / "bots"; seats.mkdir()
        (seats / "random.txt").write_text("x")
        os.environ["SEAT_BINDINGS_SEATS_DIR"] = str(seats)
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SEATS_DIR", None)
        data = self.root / "data"; data.mkdir()
        r = bq.ensure_truth_fresh(data, now=NOW)
        self.assertTrue(r["skipped"])
        self.assertFalse((data / "seat-bindings.json").exists())

    def test_success_refresh_and_flock_skip(self):
        import fcntl
        seat = self.root / "bots" / "muse"; seat.mkdir(parents=True)
        for n in ("BOT.md", "INSTRUCTION.md", "MEMORY.md"):
            (seat / n).write_text("# muse\n")
        os.environ["SEAT_BINDINGS_SEATS_DIR"] = str(self.root / "bots")
        os.environ["SEAT_BINDINGS_SKILLS_DIR"] = str(self.root / "skills")
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SEATS_DIR", None)
        self.addCleanup(os.environ.pop, "SEAT_BINDINGS_SKILLS_DIR", None)
        data = self.root / "data"; data.mkdir()
        write(data, "organization.json", {"seats": {}})
        r = bq.ensure_truth_fresh(data, now=NOW)
        self.assertTrue(r["ok"], r); self.assertTrue(r["refreshed"])
        self.assertTrue((data / "seat-bindings.json").exists())
        self.assertTrue((data / "org-bindings-reconcile.json").exists())
        # 篡改对账指纹 + 持锁 -> 跳过明标不覆盖
        recon = json.loads((data / "org-bindings-reconcile.json").read_text())
        recon["truthFingerprint"] = "tampered"
        write(data, "org-bindings-reconcile.json", recon)
        lock = open(data / ".truth-refresh.lock", "a+")
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            r2 = bq.ensure_truth_fresh(data, now=NOW)
        finally:
            lock.close()
        self.assertTrue(r2["skipped"]); self.assertIn("正在刷新", r2["reason"])

if __name__ == "__main__":
    unittest.main()
