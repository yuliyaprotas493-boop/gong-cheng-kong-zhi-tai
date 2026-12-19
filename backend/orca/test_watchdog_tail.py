#!/usr/bin/env python3
"""watchdog.log_tail 定长读回归（邮箱意见 B5 本地等价面）：
大日志只读末尾定长字节取尾 300 字，不整文件进内存。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import watchdog


class LogTailTest(unittest.TestCase):
    def test_large_log_tail_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "sse.log")
            p.write_bytes(b"A" * 1_000_000 + "尾巴END".encode())
            tail = watchdog.log_tail(p)
            self.assertEqual(len(tail), 300)
            self.assertTrue(tail.endswith("尾巴END"))

    def test_small_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "x.log")
            p.write_text("短日志", encoding="utf-8")
            self.assertEqual(watchdog.log_tail(p), "短日志")
            self.assertEqual(watchdog.log_tail(Path(tmp, "nope.log")), "")

    def test_multibyte_cut_no_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "x.log")
            p.write_bytes("汉".encode() * 5000)
            tail = watchdog.log_tail(p, chars=10, max_bytes=100)
            self.assertEqual(len(tail), 10)


if __name__ == "__main__":
    unittest.main()
