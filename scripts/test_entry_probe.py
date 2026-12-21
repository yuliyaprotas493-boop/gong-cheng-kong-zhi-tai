#!/usr/bin/env python3
"""entry_probe + gate-complete 机签回执闭环真测（真实本地 HTTP 服务，零 Mock）。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import entry_probe as ep  # noqa: E402


class _MockConsoleState:
    def __init__(self):
        self.token = "secret-tok-123"
        self.require_auth = True
        self.seq = 10
        self.advance_on_read = True
        self.source_ok = True
        self.mode = "live"
        self.page_html = "<html><body><div id='console-root'>三省六部控制台·实况</div></body></html>"


def _start_server(state: _MockConsoleState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            if state.require_auth and self.headers.get("X-Console-Token") != state.token:
                self.send_response(403)
                self.end_headers()
                self.wfile.write(b"forbidden")
                return
            if self.path == "/console":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(state.page_html.encode("utf-8"))
            elif self.path == "/fast":
                if state.advance_on_read:
                    state.seq += 1
                doc = {
                    "_envelope": {
                        "schema": "console-envelope/v1",
                        "writer_id": "refresh",
                        "seq": state.seq,
                        "updated_at": ep._now_cst().isoformat(timespec="seconds"),
                        "ttl_sec": 120,
                        "source_ok": state.source_ok,
                        "mode": state.mode,
                        "stale_reason": None if state.source_ok else "upstream_down",
                    },
                    "seats": [{"id": "hu.1", "status": "quota_ok"}],
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps(doc).encode("utf-8"))
            elif self.path == "/canary":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"canary-pong-ok")
            else:
                self.send_response(404)
                self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


class TestEntryProbeAndGate(unittest.TestCase):
    def setUp(self):
        os.environ[ep.HMAC_KEY_ENV] = "test-hmac-key-not-a-real-secret"
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.state = _MockConsoleState()
        self.srv = _start_server(self.state)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def tearDown(self):
        os.environ.pop(ep.HMAC_KEY_ENV, None)
        self.srv.shutdown()
        self.srv.server_close()
        self.td.cleanup()

    def _write_manifest(self, receipt_rel: str, task_id="T-PROBE-1", entry="console/#/live"):
        (self.root / "evidence").mkdir(exist_ok=True)
        (self.root / "evidence/review.md").write_text("# 刑部独审\n结论：通过\n理由：实测一致。\n", encoding="utf-8")
        m = {
            "task_id": task_id,
            "builders": ["工部@MiniMax"],
            "review": {"record": "evidence/review.md", "verdict": "通过", "reviewer": "刑部@Claude", "at": "2026-12-21"},
            "entry_check": {
                "record": receipt_rel,
                "entry": entry,
                "result": "通过",
                "method": "入口验证自动探针实测",
                "at": "2026-12-21",
            },
        }
        mp = self.root / "delivery.json"
        mp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
        return mp

    def test_six_gates_pass_and_strict_gate_complete_allows(self):
        r = ep.run_entry_probe(
            task_id="T-PROBE-1",
            entry="console/#/live",
            entry_url=f"{self.base}/console",
            data_url=f"{self.base}/fast",
            auth_token=self.state.token,
            dom_markers=["三省六部控制台"],
            interval_sec=0.02,
            require_advance=True,
            canary_url=f"{self.base}/canary",
            canary_expect="canary-pong-ok",
        )
        self.assertTrue(r["ok"], r)
        rec_p = self.root / "evidence" / "entry-receipt.json"
        rec_p.parent.mkdir(exist_ok=True)
        rec_p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        mp = self._write_manifest("evidence/entry-receipt.json")
        res = subprocess.run(
            [sys.executable, str(HERE / "gate-complete.py"), str(mp), "--root", str(self.root), "--strict-machine"],
            text=True, capture_output=True,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_tampered_sha_blocked_by_gate_complete(self):
        r = ep.run_entry_probe(
            task_id="T-PROBE-1", entry="console/#/live",
            entry_url=f"{self.base}/console", data_url=f"{self.base}/fast",
            auth_token=self.state.token, interval_sec=0.01,
        )
        r["git_head"] = "tampered"
        rec_p = self.root / "evidence" / "entry-receipt.json"
        rec_p.parent.mkdir(exist_ok=True)
        rec_p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        mp = self._write_manifest("evidence/entry-receipt.json")
        res = subprocess.run(
            [sys.executable, str(HERE / "gate-complete.py"), str(mp), "--root", str(self.root), "--strict-machine"],
            text=True, capture_output=True,
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("sha256", res.stdout)

    def test_unauth_leak_or_backfill_or_degraded_fails_probe(self):
        self.state.require_auth = False
        r1 = ep.run_entry_probe(
            task_id="T-1", entry="console/#/live",
            entry_url=f"{self.base}/console", data_url=f"{self.base}/fast",
            auth_token=self.state.token, interval_sec=0.01,
        )
        self.assertFalse(r1["ok"])
        self.assertFalse(r1["gates"]["auth_reachability"]["ok"])

        self.state.require_auth = True
        self.state.mode = "backfill"
        r2 = ep.run_entry_probe(
            task_id="T-2", entry="console/#/live",
            entry_url=f"{self.base}/console", data_url=f"{self.base}/fast",
            auth_token=self.state.token, interval_sec=0.01,
        )
        self.assertFalse(r2["ok"])
        self.assertFalse(r2["gates"]["live_envelope"]["ok"])

    def test_strict_machine_rejects_markdown_self_attestation(self):
        (self.root / "evidence").mkdir(exist_ok=True)
        (self.root / "evidence/entry.md").write_text("console/#/live 浏览器实测通过", encoding="utf-8")
        mp = self._write_manifest("evidence/entry.md")
        res = subprocess.run(
            [sys.executable, str(HERE / "gate-complete.py"), str(mp), "--root", str(self.root), "--strict-machine"],
            text=True, capture_output=True,
        )
        self.assertEqual(res.returncode, 1)
        self.assertIn("拒绝纯文本自证", res.stdout)

    def test_expired_receipt_rejected(self):
        old_time = ep._now_cst() - timedelta(hours=2)
        r = ep.run_entry_probe(
            task_id="T-OLD", entry="console/#/live",
            entry_url=f"{self.base}/console", data_url=f"{self.base}/fast",
            auth_token=self.state.token, interval_sec=0.01, now=old_time,
        )
        rec_p = self.root / "old-receipt.json"
        rec_p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        errs = ep.verify_entry_receipt(rec_p, expected_entry="console/#/live", expected_task_id="T-OLD")
        self.assertTrue(any("已过期" in e for e in errs), errs)

    def test_forged_receipt_rejected(self):
        # 整份造假：gates 全 ok + 自算 sha256，无 HMAC 签名 -> strict 验签拒绝
        forged = {
            "schema": ep.RECEIPT_SCHEMA, "task_id": "T-FORGE",
            "entry": "console/#/live", "entry_url": f"{self.base}/console",
            "data_url": f"{self.base}/fast", "git_head": "deadbeef",
            "at": ep._now_cst().isoformat(timespec="seconds"),
            "ttl_sec": 1800, "ok": True,
            "gates": {g: {"ok": True} for g in
                      ("auth_reachability", "dom_non_empty",
                       "live_envelope", "freshness_advance")},
        }
        forged["sha256"] = ep._canonical_sha256(forged)
        rec_p = self.root / "forged.json"
        rec_p.write_text(json.dumps(forged, ensure_ascii=False), encoding="utf-8")
        errs = ep.verify_entry_receipt(rec_p, expected_entry="console/#/live",
                                       expected_task_id="T-FORGE",
                                       require_signature=True)
        self.assertTrue(any("HMAC" in e for e in errs), errs)
        # 无密钥时 strict 同样拒绝无签回执
        saved = os.environ.pop(ep.HMAC_KEY_ENV, None)
        try:
            errs2 = ep.verify_entry_receipt(rec_p, require_signature=True)
            self.assertTrue(any("strict 拒绝无签" in e for e in errs2), errs2)
        finally:
            if saved:
                os.environ[ep.HMAC_KEY_ENV] = saved
        # gate strict 默认开也拦伪造回执
        (self.root / "evidence").mkdir(exist_ok=True)
        (self.root / "evidence/forged.json").write_text(
            json.dumps(forged, ensure_ascii=False), encoding="utf-8")
        mp = self._write_manifest("evidence/forged.json", task_id="T-FORGE")
        res = subprocess.run(
            [sys.executable, str(HERE / "gate-complete.py"), str(mp),
             "--root", str(self.root)],
            text=True, capture_output=True,
            env={**os.environ, ep.HMAC_KEY_ENV: "test-hmac-key-not-a-real-secret"},
        )
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("HMAC", res.stdout)

    def test_git_head_mismatch_rejected(self):
        r = ep.run_entry_probe(
            task_id="T-HEAD", entry="console/#/live",
            entry_url=f"{self.base}/console", data_url=f"{self.base}/fast",
            auth_token="secret-tok-123",
        )
        rec_p = self.root / "head.json"
        rec_p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        errs = ep.verify_entry_receipt(
            rec_p, expected_git_head="0123456789abcdef0123456789abcdef01234567",
            require_signature=True)
        self.assertTrue(any("git_head" in e for e in errs), errs)

    def test_auth_token_not_cli_arg(self):
        res = subprocess.run(
            [sys.executable, str(HERE / "entry_probe.py"), "--help"],
            text=True, capture_output=True)
        self.assertNotIn("--auth-token", res.stdout)
        self.assertIn(ep.AUTH_TOKEN_ENV, (HERE / "entry_probe.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
