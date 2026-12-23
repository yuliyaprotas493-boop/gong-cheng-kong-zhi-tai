#!/usr/bin/env python3
"""Offline Linux stress checks. No configured models, user data or remote calls."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/orca"))
import elastic_schedule as schedule
import model_resources as resources

POLICY = {"perSeat": 1, "reserveMiB": 1024, "workerMiB": 512}


def crash_worker(root, handshake):
    with patch.object(schedule, "available_mib", return_value=8192):
        with schedule.reserve(root, resources, "first", "shared", POLICY) as reason:
            if reason:
                raise RuntimeError(reason)
            os.write(handshake, b"1")
            sys.stdin.readline()
            os._exit(9)  # simulate losing the process before context manager cleanup


def recovery():
    import select
    with tempfile.TemporaryDirectory() as root, patch.object(schedule, "available_mib", return_value=8192):
        reader, writer = os.pipe()
        with subprocess.Popen([sys.executable, __file__, root, str(writer)],
                              stdin=subprocess.PIPE, pass_fds=(writer,)) as child:
            os.close(writer)
            try:
                if not select.select([reader], [], [], 10)[0] or os.read(reader, 1) != b"1":
                    raise RuntimeError("worker failed to acquire lease")
                with schedule.reserve(root, resources, "second", "shared", POLICY) as reason:
                    if reason != "pool_reserved":
                        raise RuntimeError("concurrent reservation was not blocked")
            finally:
                os.close(reader)
                child.stdin.close()
                if child.wait(timeout=5) != 9:
                    raise RuntimeError("worker did not take the simulated crash path")
        with schedule.reserve(root, resources, "second", "shared", POLICY) as reason:
            if reason:
                raise RuntimeError("lease leaked after exit")


def dense_plan():
    rows = [[i // 10, [], [[p, p % 2] for p in range(256)]] for i in range(100)]
    request = json.dumps([20, 3, 8192, 2048, 768, schedule.pack_routes(rows)], separators=(",", ":"))
    times = []
    for _ in range(12):
        start = time.perf_counter()
        result = subprocess.run(["prlimit", "--as=33554432", str(resources.org._console_core_bin()),
                                 "elastic-plan", "--stdin"], input=request, text=True,
                                capture_output=True, check=True, timeout=5)
        times.append((time.perf_counter() - start) * 1000)
        pairs = json.loads(result.stdout)
        if (len(pairs) != 8 or len({p for _, p in pairs}) != 8 or len({i for i, _ in pairs}) != 8
                or any(p % 2 for _, p in pairs)):
            raise RuntimeError("unexpected allocation under memory cap")
    return round(statistics.median(times), 2)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        crash_worker(sys.argv[1], int(sys.argv[2]))
    else:
        recovery()
        print(json.dumps({"reclaimed": True, "steps": 100, "pools": 256, "plannerLimitMiB": 32,
                          "runs": 12, "medianMs": dense_plan()}))
