"""Offline A/B. Each sample calls one revision and two attention checks.
Linux ru_maxrss for reaped children can include pre-exec memory. The live
worker's VmHWM is shown separately. None of these figures are additive.
"""
import hashlib
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/channels"))
from channel_tasks import ChannelTasks
from channel_tasks_judge import _batch_check

ROUNDS = 300


def benchmark(mode):
    for key in ("CONSOLE_CORE_BIN", "CONSOLE_CORE_STREAM", "BATCH_RUST_CHECK",
                "CHANNEL_TASK_RUST_CHECK", "ROUTE_ATTENTION_RUST_CHECK"):
        os.environ.pop(key, None)
    if mode == "cli":
        os.environ["CONSOLE_CORE_STREAM"] = "0"
    tasks = ChannelTasks()
    tasks._data["attention"] = {
        str(i): dict(id=str(i), task_id=None, type="question", state="open",
                     title="复核", body="", created_at=f"2026-01-01T00:{i:02}:00Z")
        for i in range(8)
    }
    oracle = (tasks.attention_counts_python(), tasks.attention_queue_python())
    spawns = []

    def audit(event, args):
        if event == "subprocess.Popen":
            spawns.append(args[1][1])

    sys.addaudithook(audit)
    samples, answers = [], []
    for i in range(ROUNDS):
        start = time.perf_counter_ns()
        tasks._check_revision({"id": "local", "revision": i}, i)
        value = tasks.attention_counts_and_queue()
        samples.append((time.perf_counter_ns() - start) / 1e6)
        if value != oracle:
            raise ValueError("oracle mismatch")
        answers.append(value)
    proc = _batch_check._stream.proc
    hwm = None
    if proc is not None:
        status = Path(f"/proc/{proc.pid}/status").read_text()
        hwm = int(next(s.split()[1] for s in status.splitlines() if s.startswith("VmHWM:")))
    _batch_check._stream.close()
    return dict(rounds=ROUNDS, digest=hashlib.sha256(json.dumps(answers).encode()).hexdigest(),
                spawns=len(spawns), streamStarts=spawns.count("batch-stream"),
                totalMs=round(sum(samples), 2), firstMs=round(samples[0], 3),
                medianMs=round(statistics.median(samples), 3),
                p95Ms=round(sorted(samples)[int(ROUNDS*.95)-1], 3),
                hostPeakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                childRusageKiB=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                streamVmHWMKiB=hwm)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        print(json.dumps(benchmark(sys.argv[1])))
    else:
        results = {mode: json.loads(subprocess.check_output([sys.executable, __file__, mode]))
                   for mode in ("cli", "auto")}
        if (results["cli"]["digest"] != results["auto"]["digest"]
                or results["cli"]["spawns"] != 2 * ROUNDS
                or results["auto"]["spawns"] != 2 or results["auto"]["streamStarts"] != 1):
            raise RuntimeError(results)
        print(json.dumps(results, indent=2))
