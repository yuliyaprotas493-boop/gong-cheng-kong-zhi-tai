#!/usr/bin/env python3
"""SSE 纳入 watchdog 巡检测试 (2026-12-15)。

真进程部分用临时端口/pidfile/log, 不碰现行 8765 与 live 状态文件;
假活判定用打补丁的探活结果, 不等真 120s。
跑: python3 -m unittest test_sse_watchdog -v
"""
import json, os, signal, socket, sys, tempfile, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import health, watchdog  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeAliveLogic(unittest.TestCase):
    def setUp(self):
        self.orig = {k: getattr(watchdog, k) for k in
                     ("sse_pid", "sse_healthz", "sse_heartbeat_probe",
                      "SSE_WATCH_FILES", "SSE_PIDFILE")}
        self.td = tempfile.TemporaryDirectory()
        watchdog.SSE_PIDFILE = Path(self.td.name) / ".sse.pid"
        watchdog.state["sse"] = watchdog.new_line_state()
        watchdog.sse_pid = lambda: 424242
        watchdog.sse_heartbeat_probe = lambda pid, hb: {
            "heartbeatOk": True, "waitSec": 0.1, "saw": "heartbeat"}

    def tearDown(self):
        for k, v in self.orig.items():
            setattr(watchdog, k, v)
        watchdog.state.pop("sse", None)
        self.td.cleanup()

    def _hz(self, seq=7, scan_age=0):
        now = time.time()
        watchdog.sse_healthz = lambda timeout=2.0: (True, {
            "ok": True, "seq": seq, "channels": ["health"], "pid": None,
            "heartbeatSec": 5, "uptimeSec": 999,
            "lastScanAt": now - scan_age}, "", 0.01)

    def test_seq_stuck_and_source_changed_is_fake(self):
        src = Path(self.td.name) / "src.json"
        src.write_text("{}")  # mtime = 现在, 在 seq 停涨期间变过
        watchdog.SSE_WATCH_FILES = [src]
        st = watchdog.state["sse"]
        st.update(ssePid=424242, sseLastSeq=7, sseSeqSince=time.time() - 300)
        self._hz(seq=7)
        h = watchdog.check_sse()
        self.assertTrue(h["fakeAlive"])
        self.assertIn("seq-stuck", h["fakeReasons"])
        self.assertFalse(h["ok"])

    def test_seq_stuck_but_source_quiet_is_not_fake(self):
        src = Path(self.td.name) / "src.json"
        src.write_text("{}")
        old = time.time() - 1000
        os.utime(src, (old, old))  # 源文件在 seq 停涨前就没动过 = 真闲
        watchdog.SSE_WATCH_FILES = [src]
        st = watchdog.state["sse"]
        st.update(ssePid=424242, sseLastSeq=7, sseSeqSince=time.time() - 300)
        self._hz(seq=7)
        h = watchdog.check_sse()
        self.assertFalse(h["fakeAlive"])
        self.assertTrue(h["ok"])

    def test_heartbeat_stopped_and_scan_stuck_are_fake(self):
        watchdog.SSE_WATCH_FILES = []
        watchdog.sse_heartbeat_probe = lambda pid, hb: {
            "heartbeatOk": False, "waitSec": 8, "saw": "nothing"}
        self._hz(seq=7, scan_age=60)
        h = watchdog.check_sse()
        self.assertTrue(h["fakeAlive"])
        self.assertIn("heartbeat-stopped", h["fakeReasons"])
        self.assertIn("scan-stuck", h["fakeReasons"])

    def test_process_alive_healthz_down_is_fake(self):
        watchdog.sse_healthz = lambda timeout=2.0: (
            False, None, "ConnectionRefusedError", 0.01)
        h = watchdog.check_sse()
        self.assertTrue(h["fakeAlive"])
        self.assertIn("healthz-down", h["fakeReasons"])
        self.assertFalse(h["ok"])


class FatalPending(unittest.TestCase):
    def test_sse_fatal_writes_pending_decision(self):
        with tempfile.TemporaryDirectory() as td:
            orig = watchdog.PENDING_FILE
            watchdog.PENDING_FILE = Path(td) / "pending-decisions.json"
            try:
                st = watchdog.new_line_state()
                for _ in range(watchdog.MAX_RESTARTS):
                    state = watchdog.apply_heal(st, False, "boom", sec=1)
                self.assertEqual(state, "FATAL")
                watchdog.pending_add_fatal("sse", st)
                items = watchdog._pending_items()
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["line"], "sse")
                self.assertEqual(items[0]["status"], "pending")
                watchdog.pending_resolve_fatal("sse", "external-fix-check-ok")
                self.assertEqual(watchdog._pending_items()[0]["status"], "resolved")
            finally:
                watchdog.PENDING_FILE = orig


class HealthAggregation(unittest.TestCase):
    def test_health_live_carries_sse_line(self):
        with tempfile.TemporaryDirectory() as td:
            status = {"lines": {"sse": {
                "ok": True, "pid": 123, "processAlive": True,
                "url": "http://127.0.0.1:8765", "healthzOk": True,
                "seq": 42, "seqStuckSec": 3.0, "heartbeatOk": True,
                "heartbeatAgeSec": 1.0, "fileAgeSec": 1.0, "limitSec": 8,
                "fakeAlive": False, "fakeReasons": [], "state": "RUNNING",
                "fails": 0, "channels": ["sessions", "quota", "health", "context"]}}}
            h = health.build_health(status, Path(td))
            self.assertIn("sse", h["lines"])
            self.assertEqual(h["lines"]["sse"]["seq"], 42)
            self.assertTrue(h["lines"]["sse"]["healthzOk"])
            self.assertIn("全部 1 线通畅", h["conclusion"])


class RealProcessHeal(unittest.TestCase):
    """真拉起 -> healthz 通 -> 外部 kill -> heal 拉回新 pid -> 停。"""

    def test_start_kill_heal_stop(self):
        with tempfile.TemporaryDirectory() as td:
            orig = {k: getattr(watchdog, k) for k in
                    ("SSE_PORT", "SSE_PIDFILE", "SSE_LOG")}
            watchdog.SSE_PORT = free_port()
            watchdog.SSE_PIDFILE = Path(td) / ".sse.pid"
            watchdog.SSE_LOG = Path(td) / "sse-server.log"
            watchdog.state["sse"] = watchdog.new_line_state()
            try:
                ok, sec, err = watchdog.heal_sse()
                self.assertTrue(ok, err)
                pid1 = watchdog.sse_pid()
                self.assertIsNotNone(pid1)
                hz_ok, hz, _, _ = watchdog.sse_healthz()
                self.assertTrue(hz_ok)
                self.assertEqual(hz["pid"], pid1)
                self.assertIn("lastScanAt", hz)
                h = watchdog.check_sse()  # 含真 /events heartbeat 探活
                self.assertTrue(h["ok"], h)
                self.assertTrue(h["heartbeatOk"], h)
                os.kill(pid1, signal.SIGKILL)  # 模拟崩了
                for _ in range(50):
                    if not watchdog.pid_alive(pid1, "sse_server.py"):
                        break
                    time.sleep(0.1)
                hz_ok, _, _, _ = watchdog.sse_healthz(timeout=1.0)
                self.assertFalse(hz_ok)
                ok, sec, err = watchdog.heal_sse()  # 巡检自愈拉回
                self.assertTrue(ok, err)
                pid2 = watchdog.sse_pid()
                self.assertIsNotNone(pid2)
                self.assertNotEqual(pid1, pid2)
                hz_ok, hz, _, _ = watchdog.sse_healthz()
                self.assertTrue(hz_ok)
                self.assertEqual(hz["pid"], pid2)
            finally:
                watchdog.sse_stop()
                for k, v in orig.items():
                    setattr(watchdog, k, v)
                watchdog.state.pop("sse", None)


if __name__ == "__main__":
    unittest.main()
