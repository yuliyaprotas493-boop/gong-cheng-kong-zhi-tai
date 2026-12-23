"""Offline status timings with a shared goal contract, without ACP or model calls."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import resource
import statistics
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/orca"))
from test_goal_runner import ChannelTasks, GoalRunnerTests, gr


def bench(steps, context_bytes, count=21):
    case = GoalRunnerTests()
    try:
        case.setUp()
        case.contract["steps"] = [dict(case.contract["steps"][0], key=f"x{i}") for i in range(steps)]
        case.contract["maxDispatches"] = steps
        if context_bytes:
            case.contract["contextFiles"] = {"shared/docs.txt": "a" * context_bytes}
        case.create()
        full = ChannelTasks(case.db)
        expected = gr.snapshot_status(full, case.id, gr.load_goal(full, case.id))
        if len(expected["steps"]) != steps or any(step["state"] != "ready" for step in expected["steps"]):
            raise RuntimeError("fixture steps must be ready")
        elapsed, cpu = [], []
        for _ in range(count):
            begin = time.perf_counter_ns()
            start = time.thread_time_ns()
            result = gr.status(case.db, case.id)
            cpu.append((time.thread_time_ns() - start) / 1e6)
            elapsed.append((time.perf_counter_ns() - begin) / 1e6)
            if result != expected:
                raise RuntimeError("projected status differs from full ledger")
        print(json.dumps(dict(steps=steps, contextBytes=context_bytes, reads=count,
                              medianMs=round(statistics.median(elapsed), 3),
                              threadCpuMedianMs=round(statistics.median(cpu), 3),
                              processPeakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))
    finally:
        case.doCleanups()


def cancel_race(readers=8, polls=80, writes=40):
    """Exercise real atomic commits. Number of overlaps varies by scheduler."""
    with tempfile.TemporaryDirectory() as root:
        store = ChannelTasks(Path(root) / "ledger.json")
        store.create_channel("group", "muse.1", members=["bing.1"], channel_id="work")
        task = store.post_message("work", "active")["id"]
        for _ in range(4):
            store.post_message("work", "x" * 20000)
        gate = threading.Barrier(readers + 1, timeout=15)

        def read():
            probe = store.cancellation_check(task)
            if probe() is not False:
                raise RuntimeError("initial probe failed")
            gate.wait()
            errors = 0
            for _ in range(polls):
                try:
                    if probe() is not False:
                        raise RuntimeError("reported cancellation before commit")
                except ValueError:
                    errors += 1
            return errors, probe

        with ThreadPoolExecutor(readers) as pool:
            futures = [pool.submit(read) for _ in range(readers)]
            gate.wait()
            for i in range(writes):
                store.update_channel("work", instructions=str(i))
            results = [f.result() for f in futures]
        store.cancel(task)
        stopped = sum(probe() is True for _, probe in results)
        failures = sum(errors for errors, _ in results)
        print(json.dumps(dict(readers=readers, polls=readers * polls, writes=writes,
                              checkErrors=failures, observedCancellation=stopped)))
        if stopped != readers or failures:
            raise RuntimeError("cancellation probe failure")


if __name__ == "__main__":
    for size in (2, 32, 100):
        for context in (0, 60000):
            bench(size, context)
    cancel_race()
