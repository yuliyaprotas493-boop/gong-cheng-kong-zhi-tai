#!/usr/bin/env python3
"""test_sse_auth.py — 外审修复2：/meta/fast/slow/events 令牌+Host 校验真测。

跑：cd backend/orca && python3 -m unittest test_sse_auth -v
"""
import http.client
import json
import os
import stat
import tempfile
import threading
import time
import unittest

from sse_server import SSEServer, load_or_create_token

TOKEN = "test-token-0123456789abcdef0123456789"


class TestSseAuth(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sse-auth-")
        feed = os.path.join(self.dir, "feed.json")
        with open(feed, "w", encoding="utf-8") as f:
            json.dump({"generatedAt": "2026-12-19T00:00:00Z"}, f)
        self.srv = SSEServer("127.0.0.1", 0, watch={}, heartbeat=0.2,
                             poll_interval=0.05, host_files={"feed": feed},
                             token=TOKEN).start()
        self.addCleanup(self.srv.stop)

    def get(self, path, token=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=4)
        try:
            headers = {}
            if token is not None:
                headers["X-Console-Token"] = token
            if host is not None:
                headers["Host"] = host
            conn.request("GET", path, headers=headers)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def test_data_routes_require_token(self):
        for path in ("/meta", "/fast", "/slow", "/events"):
            self.assertEqual(self.get(path)[0], 403, path)
            self.assertEqual(self.get(path, token="wrong")[0], 403, path)

    def test_data_routes_ok_with_token_and_loopback_host(self):
        for path in ("/meta", "/fast", "/slow"):
            code, _ = self.get(path, token=TOKEN)
            self.assertEqual(code, 200, path)
            code, _ = self.get(path, token=TOKEN,
                               host=f"localhost:{self.srv.port}")
            self.assertEqual(code, 200, path)

    def test_bad_host_rejected_even_with_token(self):
        for host in ("evil.example", "evil.example:8765",
                     f"127.0.0.1:{self.srv.port + 1}", "127.0.0.1.evil.example",
                     "user@127.0.0.1", "[::1]"):
            self.assertEqual(self.get("/meta", token=TOKEN, host=host)[0],
                             403, host)

    def test_non_ascii_token_403_not_disconnect(self):
        import socket
        with socket.create_connection(("127.0.0.1", self.srv.port),
                                      timeout=4) as s:
            s.sendall("GET /meta HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                      "X-Console-Token: tökén\r\nConnection: close\r\n\r\n"
                      .encode("utf-8"))
            head = s.recv(200).decode("utf-8", "replace")
        self.assertIn("403", head.splitlines()[0])

    def test_healthz_host_only_no_token(self):
        self.assertEqual(self.get("/healthz")[0], 200)
        self.assertEqual(self.get("/healthz", host="evil.example")[0], 403)


class TestTokenSymlink(unittest.TestCase):
    """Gemini 止血 hunk1 + 刑部必改：token 路径 symlink 拒读拒写四例。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sse-token-")
        self.target = os.path.join(self.dir, "target")
        self.link = os.path.join(self.dir, ".sse-host-token")

    def _write_target(self, text):
        with open(self.target, "w", encoding="utf-8") as f:
            f.write(text)

    def _read_target(self):
        with open(self.target, encoding="utf-8") as f:
            return f.read()

    def test_short_symlink_refused_target_untouched(self):
        self._write_target("short\n")
        os.symlink(self.target, self.link)
        with self.assertRaises(OSError):
            load_or_create_token(self.link)
        self.assertEqual(self._read_target(), "short\n")

    def test_dangling_symlink_refused_target_not_created(self):
        os.symlink(self.target, self.link)
        with self.assertRaises(OSError):
            load_or_create_token(self.link)
        self.assertFalse(os.path.exists(self.target))
        self.assertTrue(os.path.islink(self.link))

    def test_valid_symlink_refused_not_followed(self):
        planted = "a" * 64 + "\n"
        self._write_target(planted)
        os.symlink(self.target, self.link)
        with self.assertRaises(OSError):
            load_or_create_token(self.link)
        self.assertEqual(self._read_target(), planted)

    def test_normal_file_works(self):
        path = os.path.join(self.dir, "plain-token")
        with self.subTest("不存在则新建 0600 且可复读"):
            tok = load_or_create_token(path)
            self.assertGreaterEqual(len(tok), 32)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(load_or_create_token(path), tok)
        with self.subTest("短 token 普通文件重写并收紧权限"):
            with open(path, "w", encoding="utf-8") as f:
                f.write("short\n")
            os.chmod(path, 0o644)
            tok2 = load_or_create_token(path)
            self.assertGreaterEqual(len(tok2), 32)
            self.assertNotEqual(tok2, "short")
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(load_or_create_token(path), tok2)


class TestTokenHardening(unittest.TestCase):
    """止血采纳续：父目录 symlink / 硬链接 / FIFO 三残余根治。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sse-token2-")

    def test_parent_dir_symlink_refused_not_written_outside(self):
        real = os.path.join(self.dir, "real")
        os.mkdir(real)
        linkdir = os.path.join(self.dir, "linkdir")
        os.symlink(real, linkdir)
        with self.assertRaises(OSError):
            load_or_create_token(os.path.join(linkdir, ".sse-host-token"))
        self.assertFalse(os.path.exists(os.path.join(real, ".sse-host-token")))
        self.assertEqual(os.listdir(real), [])

    def test_ancestor_symlink_refused(self):
        real = os.path.join(self.dir, "real")
        sub = os.path.join(real, "sub")
        os.makedirs(sub)
        link = os.path.join(self.dir, "link")
        os.symlink(real, link)
        with self.assertRaises(OSError):
            load_or_create_token(os.path.join(link, "sub", ".sse-host-token"))
        self.assertEqual(os.listdir(sub), [])

    def test_hardlink_short_refused_other_name_unchanged(self):
        path = os.path.join(self.dir, ".sse-host-token")
        other = os.path.join(self.dir, "other")
        with open(path, "w", encoding="utf-8") as f:
            f.write("short\n")
        os.link(path, other)
        with self.assertRaises(OSError):
            load_or_create_token(path)
        with open(other, encoding="utf-8") as f:
            self.assertEqual(f.read(), "short\n")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "short\n")
        self.assertEqual(os.stat(path).st_nlink, 2)

    def test_hardlink_valid_refused_other_name_unchanged(self):
        path = os.path.join(self.dir, ".sse-host-token")
        other = os.path.join(self.dir, "other")
        planted = "b" * 64 + "\n"
        with open(path, "w", encoding="utf-8") as f:
            f.write(planted)
        os.link(path, other)
        with self.assertRaises(OSError):
            load_or_create_token(path)
        with open(other, encoding="utf-8") as f:
            self.assertEqual(f.read(), planted)

    def test_fifo_refused_quickly_not_blocking(self):
        path = os.path.join(self.dir, ".sse-host-token")
        os.mkfifo(path)
        outcome = {}

        def run():
            try:
                outcome["tok"] = load_or_create_token(path)
            except BaseException as exc:  # noqa: BLE001 - 测试收集结果
                outcome["exc"] = exc

        started = time.monotonic()
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout=2)
        elapsed = time.monotonic() - started
        self.assertFalse(worker.is_alive(),
                         "FIFO token 路径阻塞超过 2 秒")
        self.assertLess(elapsed, 2)
        self.assertIsInstance(outcome.get("exc"), OSError)
        self.assertTrue(stat.S_ISFIFO(os.lstat(path).st_mode))

    def test_normal_file_in_real_subdir_works(self):
        sub = os.path.join(self.dir, "data")
        os.mkdir(sub)
        path = os.path.join(sub, ".sse-host-token")
        tok = load_or_create_token(path)
        self.assertGreaterEqual(len(tok), 32)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(os.stat(path).st_nlink, 1)
        self.assertEqual(load_or_create_token(path), tok)
        self.assertEqual(os.listdir(sub), [".sse-host-token"])


if __name__ == "__main__":
    unittest.main()
