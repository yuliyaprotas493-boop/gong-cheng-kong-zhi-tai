"""Real local publish pipeline and synthetic watch process. Never target host data."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import snapshot_loop as loop
import snapshot_runtime as rt


class SnapshotRuntime(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.data = Path(temp)
        self.primary = self.data / "primary"
        self.secondary = self.data / "secondary"
        self.cache = rt.PublicationCache()
        self.enterContext(patch.multiple(
            loop, _publications=self.cache, DATA=self.data, PUBLISH_WEB=rt.WRITER,
            PUBLISH_OUT=self.primary, HEALTH_EXTRA_OUTS=[self.secondary]))
        self.name = "dashboard-live.json"
        self.src = self.data / self.name
        self.src.write_text(json.dumps(dict(schema=loop.DASHBOARD_SCHEMA, generatedAt=loop.now_iso())))

    def publish(self):
        result = {}
        loop.publish_live_step(result, "dashboard", self.name, loop.DASHBOARD_SCHEMA, 1800,
                               True, "test", "test", "test")
        return result

    def test_expiry_and_bad_output_are_not_hidden(self):
        self.assertTrue(self.publish()["dashboardStep"]["ok"])
        with patch.object(loop, "age_sec", return_value=1801):
            stale = self.publish()
            self.assertTrue(stale["dashboardStep"]["unchanged"])
            self.assertIn("过期", stale["dashboardError"])
        (self.secondary / self.name).unlink()
        self.assertNotIn("unchanged", self.publish()["dashboardStep"])
        target = self.primary / self.name
        previous = target.stat().st_mtime_ns
        target.write_text("x" * self.src.stat().st_size)
        os.utime(target, ns=(previous, previous))
        self.assertNotIn("unchanged", self.publish()["dashboardStep"])
        self.assertEqual(target.read_bytes(), self.src.read_bytes())
        self.src.write_text("broken")
        self.assertIn("dashboardError", self.publish())
        self.assertFalse(target.exists())
        self.assertFalse(self.cache.last)

    def test_untrusted_writer_and_source_race_never_memoized(self):
        def race(cmd, **kwargs):
            step = rt.run(cmd, **kwargs)
            self.src.write_text("{}")
            return step

        with patch.object(loop, "run", side_effect=race):
            self.assertIn("dashboardError", self.publish())
        self.assertFalse(self.cache.last)
        with patch.object(loop, "PUBLISH_WEB", self.src), patch.object(
                loop, "run", return_value={"ok": False, "err": "test"}) as invoked:
            self.publish()
            self.publish()
            self.assertEqual(invoked.call_count, 2)

    def test_redacted_realtime_projection_is_the_only_valid_output(self):
        src = self.data / rt.REALTIME
        src.write_text(json.dumps(dict(schema=loop.REALTIME_SEARCH_SCHEMA,
                                       generatedAt=loop.now_iso(), rawDetails="synthetic-secret")))
        for expected in (False, True, False):
            result = {}
            loop.publish_live_step(result, "rt", rt.REALTIME, loop.REALTIME_SEARCH_SCHEMA, 300,
                                   True, "test", "test", "test")
            self.assertNotIn("rtError", result)
            self.assertEqual(bool(result["rtStep"].get("unchanged")), expected)
            target = self.primary / rt.REALTIME
            self.assertTrue(json.loads(target.read_text())["redacted"])
            self.assertNotIn("synthetic-secret", target.read_text())
            if expected:
                target.write_bytes(src.read_bytes())

    def test_pressure_defers_only_optional_diagnostics(self):
        (self.data / "health-live.json").write_text(json.dumps(
            dict(schema="console-health/v1", goalAutorun={}, at=loop.now_iso())))
        advisory = self.data / "advisory-live.json"
        old = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()
        advisory.write_text(json.dumps(dict(state="ok", generatedAt=old)))
        state = dict(cycles=0, failures=0)
        source = self.data / "console-snapshot.json"
        core = self.data / "core"
        core.touch()
        script = rt.BACKEND.parent / "scripts/advisory_live.py"
        calls = []

        def invoke(cmd, **kwargs):
            if cmd[0] == str(core):
                source.write_text(json.dumps(dict(generatedAt=loop.now_iso())))
            elif cmd[1] == str(script):
                calls.append(1)
                advisory.write_text(json.dumps(dict(state="ok", generatedAt=loop.now_iso())))
            else:
                self.assertEqual(cmd[1], str(rt.WRITER))
                return rt.run(cmd, **kwargs)
            return {"ok": True, "rc": 0, "err": ""}

        self.enterContext(patch.dict(os.environ, CONSOLE_DATA_DIR=str(self.data), CONSOLE_HEALTH_SRC=str(self.data / "health-live.json")))
        self.enterContext(patch.multiple(
            loop, run=invoke, ADVISORY_REFRESH=True, ADVISORY_LIVE_PY=script,
            CONTEXT_REFRESH=False, BOT_QUOTA_REFRESH=False, TASKS_REFRESH=False,
            SKILL_REGISTRY_REFRESH=False, SANSHENG_REFRESH=False, REALTIME_SEARCH_REFRESH=False,
            HEARTBEAT_PROJECTION_REFRESH=False, SUPERVISOR_LIVENESS_REFRESH=False,
            CORE_BIN=core, SNAPSHOT=source, PUBLISHED=self.primary / source.name,
            HEARTBEAT=self.data / "heartbeat.json"))
        with patch.object(loop, "defer_advisory", side_effect=[True, False]):
            report = loop.cycle(state)
            self.assertTrue(report["ok"])
            self.assertIn("过期", report["advisoryError"])
            self.assertFalse(report["advisoryProduceStep"]["ok"])
            self.assertFalse(calls)
            self.assertTrue(json.loads(loop.HEARTBEAT.read_text())["advisoryError"])
            self.assertNotIn("advisoryError", loop.cycle(state))
            self.assertEqual(calls, [1])

    def test_signal_stops_stubborn_child_and_prevents_followup(self):
        guard = self.data / "guard.py"
        guard.write_text("import signal,time,pathlib\n"
                         "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                         "pathlib.Path(__file__).with_suffix('.running').touch()\n"
                         "time.sleep(30)\n")
        marker = guard.with_suffix(".running")
        writer = self.data / "fake-writer.py"
        writer.write_text("import pathlib; pathlib.Path(__file__).with_suffix('.ran').touch()")
        env = dict(PATH=os.environ["PATH"], CONSOLE_DATA_DIR=str(self.data),
                   SNAPSHOT_PUBLISH_OUT=str(self.primary), CONTEXT_GUARD_PY=str(guard),
                   PUBLISH_WEB_PY=str(writer), CONSOLE_CORE_BIN=str(self.data / "absent"))
        for step in ("BOT_QUOTA", "TASKS", "SUPERVISOR_LIVENESS", "HEARTBEAT_PROJECTION", "ADVISORY"):
            env[f"SNAPSHOT_{step}_REFRESH"] = "0"
        with subprocess.Popen([sys.executable, loop.__file__, "--watch", "30"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                start = time.monotonic()
                while not marker.exists() and proc.poll() is None and time.monotonic() - start < 5:
                    time.sleep(0.02)
                self.assertTrue(marker.exists())
                proc.terminate()
                _, err = proc.communicate(timeout=4)
                self.assertEqual(proc.returncode, 0, err)
                self.assertFalse(writer.with_suffix(".ran").exists())
                self.assertFalse((self.data / ".snapshot-loop.pid").exists())
            finally:
                if proc.poll() is None:
                    proc.kill()

    def test_status_reports_the_published_snapshot_not_the_last_tasks_file(self):
        snapshot = self.data / "console-snapshot.json"
        published = self.primary / snapshot.name
        heartbeat = self.data / "heartbeat.json"
        now = loop.now_iso()
        old = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()
        for out in (self.primary, self.secondary):
            out.mkdir()
            for name in ("tasks", "skill-registry", "health", "bot-quota"):
                (out / f"{name}-live.json").write_text(json.dumps(dict(generatedAt=now)))
        self.enterContext(patch.multiple(
            loop, SNAPSHOT=snapshot, PUBLISHED=published, HEARTBEAT=heartbeat, daemon_pid=lambda: 123))
        heartbeat.write_text(json.dumps(dict(stale=False, lastCycleAt=now, intervalSec=30)))
        for generated, stale in ((old, True), (now, False)):
            for path in (snapshot, published):
                path.write_text(json.dumps(dict(generatedAt=generated)))
            report = loop.status()
            self.assertEqual(report["publishedGeneratedAt"], generated)
            self.assertEqual(report["stale"], stale)
        snapshot.unlink()
        self.assertTrue(loop.status()["stale"])

    def test_advisory_memory_threshold_and_custom_script(self):
        script = rt.BACKEND.parent / "scripts/advisory_live.py"
        with patch.object(Path, "is_file", return_value=True), patch(
                "elastic_host.available_mib", side_effect=[0, 511, 512]):
            self.assertFalse(rt.defer_advisory(self.data / "custom.py"))
            self.assertTrue(rt.defer_advisory(script))
            self.assertTrue(rt.defer_advisory(script))
            self.assertFalse(rt.defer_advisory(script))
