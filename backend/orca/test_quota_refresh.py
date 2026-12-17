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
                return {"step":name,"ok":True}
            with patch.object(refresh,"QUOTA_SRC",src),patch.object(refresh,"QUOTA_LIVE",live), \
                 patch.object(refresh,"run_step",side_effect=run_step), \
                 patch.object(refresh,"daemon_pid",return_value=None), \
                 patch.object(refresh,"console_wire",side_effect=lambda ok:{"step":"wire","ok":ok}), \
                 patch.object(refresh,"status",return_value={}),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(refresh.refresh(),1)
            self.assertIsNone(json.loads(live.read_text())["fetched_at"])
            self.assertEqual(json.loads(src.read_text()),old)

    def test_missing_queue_not_reported_as_empty(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.object(watchdog,"QUEUE",Path(d)/"missing"):
                self.assertEqual(watchdog.queue_backlog(),(None,None))
