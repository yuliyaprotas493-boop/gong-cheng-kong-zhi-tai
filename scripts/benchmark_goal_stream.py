"""Offline end-to-end A/B including goal setup, disk writes and fake clients.

One isolated Python process per mode. Both tests run the real scheduler and
assert the exact order of simulated prompts, receipts, dependencies and approval.
"""
from collections import Counter
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "backend/core-rust/target/release/console-core"
ROUNDS = 5


def measure(mode):
    for key in list(os.environ):
        if key.endswith("_RUST_CHECK") or key in ("CONSOLE_CORE_BIN", "CONSOLE_CORE_STREAM"):
            del os.environ[key]
    if mode == "cli":
        os.environ["CONSOLE_CORE_STREAM"] = "0"
    spawns = Counter()

    def audit(event, args):
        if event == "subprocess.Popen":
            if os.fspath(args[0]) != str(CORE):
                raise RuntimeError("unexpected non-core subprocess")
            spawns[args[1][1]] += 1
        if event == "socket.connect":
            raise RuntimeError("unexpected network access")

    sys.addaudithook(audit)
    sys.path.insert(0, str(ROOT / "backend/orca"))
    from test_goal_runner import GoalRunnerTests
    from test_goal_review import GoalReviewTests
    scenarios = {
        "manual": (GoalRunnerTests, "test_goal_dag_and_explicit_user_acceptance"),
        "automatic": (GoalReviewTests, "test_automatic_review_full_dependency_loop_and_user_acceptance"),
    }
    report = {}
    for name, (case, method) in scenarios.items():
        spawns.clear()
        samples = []
        for _ in range(ROUNDS):
            result = unittest.TestResult()
            start = time.perf_counter()
            case(method).run(result)
            samples.append((time.perf_counter() - start) * 1000)
            if result.skipped or not result.wasSuccessful() or result.testsRun != 1:
                raise RuntimeError(result.skipped, result.errors, result.failures)
        report[name] = dict(rounds=ROUNDS, medianMs=round(statistics.median(samples), 2),
                            firstMs=round(samples[0], 2), spawns=dict(spawns))
    report["hostPeakKiB"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return report


if __name__ == "__main__":
    if len(sys.argv) == 2:
        print(json.dumps(measure(sys.argv[1])))
    else:
        results = {mode: json.loads(subprocess.check_output([sys.executable, __file__, mode]))
                   for mode in ("cli", "auto")}
        # The automatic loop follows the manual loop in the same host.
        starts = sum(sum(results["auto"][key]["spawns"].values())
                     for key in ("manual", "automatic"))
        if starts != 2 or results["auto"]["manual"]["spawns"].get("batch-stream") != 1:
            raise RuntimeError(results)
        print(json.dumps(results, indent=2))
