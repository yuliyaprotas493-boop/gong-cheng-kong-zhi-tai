"""Compare legacy and contended requests against the same local Rust binary.

Synthetic snapshots only. Measures planning including process startup, never
grants a lease or starts an agent. No network access or production state.
"""
import argparse
import json
import os
from pathlib import Path
import resource
from statistics import median
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/orca"))
from elastic_schedule import solve

POLICY = dict(perSeat=20, reserveMiB=1024, workerMiB=512)
ROWS = [[i // 20, [], [[p, int(p % 3 == 0)] for p in range(32)]] for i in range(100)]


def benchmark(binary, repeats):
    scenarios = [
        ("single", 8192, 0, 1, 10, 10),
        ("contended", 8192, 0, 2, 10, 5),
        ("mixed_workers", 8192, 9, 1, 10, 1),
        ("no_capacity", 8192, 10, 1, 10, 0),
        ("tight_memory", 2048, 0, 2, 2, 1),
        ("pressure", 1024, 0, 2, 0, 0),
        ("recovered", 8192, 0, 1, 10, 10),
    ]
    samples = [[], []]
    plans = {}
    for n in range(repeats):
        for name, memory, busy, goals, old_size, new_size in scenarios:
            for variant in (n % 2, 1 - n % 2):
                capacity = (10, busy, goals) if variant else None
                start = time.perf_counter_ns()
                result = solve(binary, ROWS, 10, POLICY, memory, capacity=capacity)
                samples[variant].append((time.perf_counter_ns() - start) / 1e6)
                if len(result) != (new_size if variant else old_size):
                    raise RuntimeError(f"unexpected assignment count for {name}")
                plans.setdefault(name, {})[("legacy", "governed")[variant]] = len(result)
    return dict(plans=plans, scenarios=len(scenarios), repeats=repeats,
                plannerProcesses=sum(map(len, samples)), modelCalls=0,
                hostPeakRssKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                largestChildRssKiB=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                medianMs={name: round(median(rows), 3) for name, rows in zip(("legacy", "governed"), samples)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=os.getenv(
        "CONSOLE_CORE_BIN", str(ROOT / "backend/core-rust/target/release/console-core")))
    parser.add_argument("--repeats", type=int, default=10)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 1000:
        parser.error("--repeats must be 1..1000")
    print(json.dumps(benchmark(args.binary, args.repeats), indent=2))
