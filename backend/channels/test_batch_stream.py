"""Local POSIX pipes only. Build console-core --release first."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import channel_tasks_judge as judge
from channel_tasks import ChannelTasks
from channel_tasks_rust import _revision_case

batch = judge._batch_check
BINARY = HERE.parent / "core-rust/target/release/console-core"
COUNTS = {"kind": "attention_counts", "items": [], "containerError": None}


def run(path=BINARY, case=COUNTS, timeout=2):
    return batch.run_batch(path, [("route-attention", case)],
                           {"route-attention"}, {}, timeout)[0]


class StreamTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(select, "poll"), "requires pollable pipes")
        env = patch.dict(os.environ, CONSOLE_CORE_STREAM="1", CONSOLE_CORE_BIN="",
                         CHANNEL_TASK_RUST_CHECK="", ROUTE_ATTENTION_RUST_CHECK="",
                         BATCH_RUST_CHECK="")
        env.start()
        self.addCleanup(env.stop)
        batch._stream.close()
        self.addCleanup(batch._stream.close)

    def test_default_single_cli_then_shared_process_and_rollback(self):
        os.environ.pop("CONSOLE_CORE_STREAM")
        tasks = ChannelTasks()
        with patch.object(subprocess, "Popen", wraps=subprocess.Popen) as popen:
            ref = tasks.attention_counts_and_queue()
            self.assertIsNone(batch._stream.proc)
            tasks._check_revision({"id": "local", "revision": 3}, 3)
            self.assertEqual(tasks.attention_counts_and_queue(), ref)
            self.assertEqual(batch._stream.sequence, 2)
            os.environ["CONSOLE_CORE_STREAM"] = "0"
            self.assertEqual(tasks.attention_counts_and_queue(), ref)
            self.assertIsNone(batch._stream.proc)
            os.environ["BATCH_RUST_CHECK"] = "0"
            self.assertEqual(tasks.attention_counts_and_queue(), ref)
            self.assertEqual([c.args[0][1] for c in popen.call_args_list],
                             ["batch-check", "batch-stream", "batch-check",
                              "route-attention-check", "route-attention-check"])
            self.assertLessEqual(set(popen.call_args_list[1].kwargs["env"]), {"PATH"})

    def test_three_additional_kernels(self):
        cases = [
            ("org", {"kind": "validate_bindings", "bindings": []}),
            ("resource-config", {"kind": "pool_config", "raw": None}),
            ("model-resources", {"kind": "funding", "fundingKind": "free",
                                 "allowIsTrue": False, "quotaTruthy": None}),
        ]
        for check, case in cases:
            data = json.dumps({"cases": [case]})
            direct = subprocess.check_output(
                [BINARY, check + "-check", "--stdin"], input=data, text=True)
            result = batch.stream_single(BINARY, check, case, {"ValueError"})
            self.assertEqual(result, json.loads(direct)["results"][0])
        self.assertEqual(batch._stream.sequence, 3)

    def test_concurrent_replies_do_not_cross(self):
        def check(i):
            task = {"id": f"item-{i}", "revision": i}
            result = judge._run_channel_task_rust(_revision_case(task, -1))
            self.assertIn(f"task item-{i} is at revision {i},", result["error"])
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(check, range(160)))
        self.assertEqual(batch._stream.sequence, 160)

    def test_idle_exit(self):
        stream = batch._BatchStream()
        with patch.object(batch, "_stream", stream), patch.object(batch, "_IDLE_SEC", .05):
            run()
            proc = stream.proc
            stream.reaper.join(2)
            self.assertIsNotNone(proc.returncode)
            self.assertIsNone(stream.proc)

    def test_host_exit(self):
        code = """import channel_tasks_judge as j
j._run_channel_task_rust({"kind":"attention_counts","items":[],"containerError":None},
                         "route-attention-check")
print(j._batch_check._stream.proc.pid)
"""
        pid = int(subprocess.check_output([sys.executable, "-c", code], cwd=HERE, timeout=5))
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_independent_fork(self):
        ref = run()
        original = batch._stream.proc
        pid = os.fork()
        if pid == 0:
            try:
                good = (batch._stream.proc is None and run() == ref
                        and batch._stream.proc.pid != original.pid)
                batch._stream.close()
                os._exit(0 if good else 1)
            except BaseException:
                os._exit(2)
        self.assertEqual(os.waitpid(pid, 0)[1], 0)
        self.assertEqual(run(), ref)
        self.assertIs(batch._stream.proc, original)

    def test_oversize_request_rejected_before_start(self):
        with self.assertRaisesRegex(batch.BatchUnavailable, "too_large"):
            run(case={**COUNTS, "data": "x" * batch._MAX_FRAME})
        self.assertIsNone(batch._stream.proc)

    def test_large_response_and_multibyte_request(self):
        message = "判定" * 50000
        result = judge._run_channel_task_rust(_revision_case({"id": message, "revision": 2}, 1))
        self.assertIn(message, result["error"])
        self.assertEqual(run()["status"], "ok")

    def test_atomic_replacement_retires_old_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "console-core"
            replacement = Path(directory) / "new"
            shutil.copy(BINARY, binary)
            ref = run(binary)
            worker = batch._stream.proc
            shutil.copy(BINARY, replacement)
            replacement.replace(binary)
            self.assertEqual(run(binary), ref)
            self.assertIsNotNone(worker.returncode)
            self.assertNotEqual(worker.pid, batch._stream.proc.pid)

    def test_non_posix_policy(self):
        with patch.object(batch.os, "name", "nt"):
            with self.assertRaisesRegex(batch.BatchUnavailable, "unsupported"):
                batch.stream_single(BINARY, "route-attention", COUNTS, ())
            os.environ.pop("CONSOLE_CORE_STREAM")
            self.assertIsNone(batch.stream_single(BINARY, "route-attention", COUNTS, ()))

    def test_worker_failure_is_not_replayed(self):
        ref = run()
        worker = batch._stream.proc
        worker.kill()
        worker.wait()
        with self.assertRaises(batch.BatchUnavailable):
            run()
        self.assertIsNone(batch._stream.proc)
        self.assertEqual(run(), ref)

    def test_corrupt_replies_and_stalled_read_and_write(self):
        def packet(body, version=b"CC01", seq=1, size=None):
            return batch._HEADER.pack(version, seq, size or len(body)) + body

        valid = b'{"ok":true,"results":[{"status":"ok","value":true}]}'
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "fake"
            for response in (packet(valid, version=b"CC00"), packet(valid, seq=2),
                             packet(valid, size=batch._MAX_FRAME + 1), packet(valid)[:-1],
                             packet(b"{}"), packet(b"\xff"), packet(b"not JSON"),
                             packet(valid.replace(b'"ok":true', b'"ok":false,"ok":true')),
                             packet(valid.replace(b'"value":true', b'"value":NaN')),
                             packet(b'{"ok":true,"results":[{"status":"ok"}]}')):
                executable.write_text(f"#!{sys.executable}\nimport os\nos.write(1, {response!r})\n")
                executable.chmod(0o700)
                with self.assertRaises(batch.BatchUnavailable):
                    run(executable)
                self.assertIsNone(batch._stream.proc)
            executable.write_text("#!/bin/sh\nexec sleep 5\n")
            for size in (1, 1024 * 1024):
                start = time.monotonic()
                with self.assertRaisesRegex(batch.BatchUnavailable, "stream_timeout"):
                    run(executable, {**COUNTS, "extra": "x" * size}, .15)
                self.assertLess(time.monotonic() - start, 2)
                self.assertIsNone(batch._stream.proc)

    def test_queue_timeout_preserves_other_call(self):
        ref = run()
        with batch._stream.lock:
            with self.assertRaisesRegex(batch.BatchUnavailable, "queue_timeout"):
                run(timeout=.01)
        self.assertEqual(run(), ref)
        self.assertEqual(batch._stream.sequence, 2)


if __name__ == "__main__":
    unittest.main()
