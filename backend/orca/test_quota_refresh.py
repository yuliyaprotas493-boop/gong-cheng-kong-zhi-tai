"""Refresh failure must invalidate previously published quota evidence."""
import contextlib
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import refresh
import watchdog


class RefreshQuota(unittest.TestCase):
    def test_unchanged_source_not_republished_after_success_exit(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            src, live = root/"quota.json", root/"quota-live.json"
            old={"fetched_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),
                 "providers":[{"provider":"glm","ok":True,"lanes":[]}]}
            src.write_text(json.dumps(old))
            live.write_text(json.dumps(old))
            def run_step(name, cmd, **kwargs):
                if name=="bot_quota":
                    self.assertEqual(kwargs["env"]["QUOTA_SRC"],str(live))
                    self.assertTrue(json.loads(live.read_text())["refreshFailed"])
                return {"step":name,"ok":True,"rc":0,"sec":0,"out":"","err":""}
            with patch.object(refresh,"QUOTA_SRC",src),patch.object(refresh,"QUOTA_LIVE",live), \
                 patch.object(refresh,"run_step",side_effect=run_step), \
                 patch.object(refresh,"daemon_pid",return_value=None), \
                 patch.object(refresh,"console_wire",side_effect=lambda ok:{"step":"wire","ok":ok}), \
                 patch.object(refresh,"status",return_value={}),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(refresh.refresh(),1)
            self.assertIsNone(json.loads(live.read_text())["fetched_at"])
            self.assertEqual(json.loads(src.read_text()),old)

    def test_overwrite_guard_rejects_old_chain_mirror(self):
        # 条件1b: 旧链镜像 fetched_at 更新鲜但缺 antigravity 行 -> 拒绝;
        # 同集更新/失效态放行; fetched_at 更旧拒绝。
        with tempfile.TemporaryDirectory() as d:
            dst = Path(d) / "quota-live.json"
            now = datetime.datetime.now(datetime.timezone.utc)
            cur = {"fetched_at": now.isoformat(), "stale": False, "providers": [
                {"provider": "glm", "ok": True},
                {"provider": "antigravity", "ok": True}]}
            dst.write_text(json.dumps(cur))
            old_chain = {"fetched_at": (now + datetime.timedelta(minutes=5)).isoformat(),
                         "stale": False,
                         "providers": [{"provider": "glm", "ok": True}]}
            ok, err = refresh.quota_overwrite_guard(dst, old_chain)
            self.assertFalse(ok)
            self.assertIn("antigravity", err)
            same = {"fetched_at": (now + datetime.timedelta(minutes=5)).isoformat(),
                    "stale": False, "providers": cur["providers"]}
            self.assertTrue(refresh.quota_overwrite_guard(dst, same)[0])
            older = {"fetched_at": (now - datetime.timedelta(hours=1)).isoformat(),
                     "stale": False, "providers": cur["providers"]}
            self.assertFalse(refresh.quota_overwrite_guard(dst, older)[0])
            invalid = {"fetched_at": None, "stale": True, "refreshFailed": True,
                       "providers": []}
            self.assertTrue(refresh.quota_overwrite_guard(dst, invalid)[0])

    def test_missing_queue_not_reported_as_empty(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(watchdog,"QUEUE",Path(d)/"missing"):
                self.assertEqual(watchdog.queue_backlog(),(None,None))
