#!/usr/bin/env python3
"""Offline Linux comparison of Muse-style short requests. Run directly, no options.

The old arm uses bench_curve.model_task verbatim, with its helper replaced before
any calls. Empty pre-created directories stand in for hot worktrees. Both arms
write per-task files. A separate verifier reads every file after timing.
No real model, provider, credentials, network route, dispatch or budget logic.
"""
import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from multiprocessing.sharedctypes import RawArray
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

import bench_curve as old
import muse_short_mock as mock

LEVELS = (16, 20, 24, 32)
COUNT = 64
DELAY = 0.4
FAULTS = {0: (429, ""), 1: (503, ""), 2: (200, "41")}


class Server(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = False

    def __init__(self, count, faults):
        super().__init__(("127.0.0.1", 0), Handler)
        self.count, self.faults = count, faults
        self.lock = threading.Lock()
        self.seen = set()
        self.active = self.peak = self.connections = self.calls = 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(12)
        with self.server.lock:
            self.server.connections += 1

    def do_POST(self):
        server = self.server
        size = int(self.headers.get("Content-Length", 0))
        if self.path != mock.PATH or not 0 < size < 1024:
            self.send_error(400)
            return
        idx, model, prompt = json.loads(self.rfile.read(size))
        if (type(idx) is not int or not 0 <= idx < server.count
                or model != mock.MODEL or prompt != old.PROMPT):
            self.send_error(400)
            return
        with server.lock:
            server.calls += 1
            server.seen.add(idx)
            server.active += 1
            server.peak = max(server.peak, server.active)
        try:
            time.sleep(DELAY if not server.faults else 0.02)
            code, text = server.faults.get(idx, (200, "42"))
            body = json.dumps({"id": idx, "content": text}).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        finally:
            with server.lock:
                server.active -= 1


def valid(idx, status, value):
    return status == 200 and value == {"id": idx, "content": "42"}


def run_arm(legacy, lanes, faults, helpers):
    # This fork runs only the two known arms. Record the exact child PIDs at
    # spawn because some Linux guests omit /proc/PID/task/TID/children.
    class Tracked(subprocess.Popen):
        def __init__(self, argv, **kwargs):
            if argv != [sys.executable, str(old.HELPER), "chat", mock.MODEL, old.PROMPT]:
                raise ValueError("unexpected helper")
            self.index = int(kwargs["cwd"].name)
            super().__init__(argv, **kwargs)
            helpers[self.index] = self.pid

        def __exit__(self, *args):
            try:
                return super().__exit__(*args)
            finally:
                helpers[self.index] = 0

    subprocess.Popen = Tracked
    count = 4 if faults else COUNT
    old.HELPER = Path(mock.__file__).resolve()
    local = threading.local()
    clients = []

    with tempfile.TemporaryDirectory() as tmp, Server(count, faults) as server:
        os.environ.clear()
        os.environ.update(MUSE_SHORT_FIXTURE_PORT=str(server.server_port),
                          PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        dirs = [Path(tmp) / str(i) for i in range(count)]
        for path in dirs:
            path.mkdir()

        def run(idx):
            if legacy:
                return old.model_task(idx, dirs[idx], mock.MODEL, "run")
            start = time.monotonic()
            if not hasattr(local, "client"):
                local.client = mock.connect()
                clients.append(local.client)
            status, value = mock.request(local.client, idx, old.PROMPT)
            elapsed = time.monotonic() - start
            ok = valid(idx, status, value)
            path = dirs[idx] / f"result-run-{idx}.txt"
            path.write_text(f"ok={ok} seconds={elapsed:.3f} http={status}\n{(status, value)!r}\n")
            return {"seconds": round(elapsed, 3), "ok": ok, "http_status": status,
                    "disk_valid": path.exists() and path.stat().st_size > 0 and ok}

        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            start = time.monotonic()
            with ThreadPoolExecutor(max_workers=lanes) as pool:
                rows = list(pool.map(run, range(count)))
            wall = time.monotonic() - start
        finally:
            for client in clients:
                client.close()
            server.shutdown()
            thread.join()

        if server.calls != count or server.seen != set(range(count)):
            raise ValueError("request lost or duplicated")
        accepted = []
        for idx, row in enumerate(rows):
            path = dirs[idx] / f"result-run-{idx}.txt"
            status, value = ast.literal_eval(path.read_text().splitlines()[1])
            if status != row["http_status"] or (status, value["content"]) != faults.get(idx, (200, "42")):
                raise ValueError("unexpected mock response")
            if row["disk_valid"] and valid(idx, status, value):
                accepted.append(idx)
            elif not legacy and row["ok"]:
                raise ValueError("reused client accepted invalid output")
        if set(accepted) != set(range(count)) - faults.keys():
            raise ValueError("incorrect verified results")
        durations = sorted(row["seconds"] for row in rows)
        return dict(arm="old" if legacy else "reuse", lanes=lanes, requests=count,
                    connections=server.connections, peakInFlight=server.peak,
                    wallSec=round(wall, 3), p95Sec=durations[math.ceil(.95 * count) - 1],
                    http429=sum(r["http_status"] == 429 for r in rows),
                    http503=sum(r["http_status"] == 503 for r in rows),
                    rawOk=sum(r["ok"] for r in rows), verified=len(accepted),
                    goodputPerSec=round(len(accepted) / wall, 2))


def sample_tree(root, helpers, misses=None):
    # The benchmark and fixture share a process. Helpers create no descendants.
    rss = pss = processes = 0
    for pid in [root, *helpers]:
        if not pid:
            continue
        try:
            stats = Path(f"/proc/{pid}/smaps_rollup").read_text()
        except (FileNotFoundError, ProcessLookupError):
            if misses is not None:
                misses["smaps_rollup"] += 1
            continue
        for line in stats.splitlines():
            if line.startswith("Rss:"):
                rss += int(line.split()[1])
            if line.startswith("Pss:"):
                pss += int(line.split()[1])
        processes += 1
    return rss, pss, processes


def measure(legacy, lanes, faults):
    # Fork from the single-threaded sampler, never from a running HTTP server.
    helpers = RawArray("i", COUNT)
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read_fd)
        try:
            result = run_arm(legacy, lanes, faults, helpers)
            os.write(write_fd, json.dumps(result).encode())
        except BaseException:
            import traceback
            traceback.print_exc()
            os._exit(1)
        os._exit(0)
    os.close(write_fd)
    peak = (0, 0, 0)
    misses = Counter()
    samples = 0
    with os.fdopen(read_fd) as pipe:
        while True:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                break
            peak = tuple(map(max, peak, sample_tree(pid, helpers, misses)))
            samples += 1
            time.sleep(.01)
        if status or not peak[1] or (legacy and peak[2] < 2):
            raise RuntimeError("benchmark or memory sampling failed")
        return dict(json.load(pipe), treePeakRssKiB=peak[0], treePeakPssKiB=peak[1],
                    peakProcesses=peak[2], samples=samples, procReadMisses=misses["smaps_rollup"])


def main():
    if len(sys.argv) != 1:
        raise SystemExit("This offline benchmark accepts no arguments")
    cpus = sorted(os.sched_getaffinity(0))[:4]
    if len(cpus) < 4:
        raise SystemExit("Four allowed logical CPUs required")
    os.sched_setaffinity(0, cpus)
    report = dict(offline=True, affinity=cpus, delaySec=DELAY,
                  memory="Sampled Linux process tree including mock, excluding sampler. RSS double counts shared pages. PSS apportions them. Short peaks can be missed.",
                  limitations="Loopback, fixed sleep and synthetic 42 only. No TLS, real inference, quota, ACP, authorization, billing or actual Git work. P95 excludes file writes and queue wait. Wall includes file writes, excludes independent verification.",
                  negative=[measure(legacy, 4, FAULTS) for legacy in (True, False)],
                  runs=[measure(legacy, lanes, {}) for n, lanes in enumerate(LEVELS)
                        for legacy in ((True, False) if n % 2 == 0 else (False, True))])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
