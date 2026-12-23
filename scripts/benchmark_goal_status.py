#!/usr/bin/env python3
"""Offline Linux status benchmark. Only a temporary ledger is used."""
import json
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/orca"))
from test_goal_runner import GoalRunnerTests, gr


def benchmark():
    fixture = GoalRunnerTests()
    try:
        fixture.setUp()
        fixture.contract.update(maxDispatches=100, steps=[
            dict(fixture.contract["steps"][0], key=f"s{i}") for i in range(100)])
        fixture.create()
        samples, counts = [], []
        for _ in range(5):
            with patch.object(subprocess, "run", wraps=subprocess.run) as calls:
                start = time.perf_counter()
                report = gr.status(fixture.db, fixture.id)
                samples.append(round((time.perf_counter() - start) * 1000, 2))
                counts.append(calls.call_count)
            if len(report["steps"]) != 100 or any(t["state"] != "ready" for t in report["steps"]):
                raise RuntimeError("invalid benchmark: expected 100 ready steps")
        return {"steps": 100, "ms": samples, "medianMs": statistics.median(samples),
                "subprocesses": counts, "pythonPeakKiB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    print(json.dumps(benchmark()))
