"""Replay four unchanged rounds of the five slow-publication lanes in isolation.

The real local publisher and redactor write only synthetic data to temporary
directories. No collectors, models, production paths or network calls.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/orca"))
import snapshot_runtime as runtime


def replay(directory, rounds, reuse):
    data = Path(directory)
    outs = [data / "primary", data / "replica"]
    for name in sorted(runtime.STABLE):
        doc = dict(generatedAt="2026-01-01T00:00:00Z", payload="x" * 65536)
        (data / name).write_text(json.dumps(doc))
    launches = 0

    def invoke(*args, **kwargs):
        nonlocal launches
        launches += 1
        return runtime.run(*args, **kwargs)

    cache = runtime.PublicationCache()
    elapsed = []
    for _ in range(rounds):
        start = time.perf_counter()
        for name in sorted(runtime.STABLE):
            if reuse:
                step = cache.publish(invoke, runtime.WRITER, data, outs, name)
            else:
                cmd = [sys.executable, str(runtime.WRITER), "--out", str(outs[0]),
                       "--out", str(outs[1]), "--files", name]
                step = invoke(cmd, timeout=60, env={**os.environ, "CONSOLE_DATA_DIR": str(data)})
            expected = runtime.expected_digest(runtime.WRITER, data / name)
            if not step["ok"] or any(runtime.digest(out / name) != expected for out in outs):
                raise RuntimeError(f"invalid copy for {name}")
        elapsed.append(round((time.perf_counter() - start) * 1000, 2))
    child = resource.getrusage(resource.RUSAGE_CHILDREN)
    return dict(rounds=rounds, publisherProcesses=launches, firstMs=elapsed[0],
                warmMedianMs=statistics.median(elapsed[1:]), totalMs=round(sum(elapsed), 2),
                childCpuMs=round((child.ru_utime + child.ru_stime) * 1000, 2),
                parentPeakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                largestChildKiB=child.ru_maxrss, verifiedCopies=len(outs) * len(runtime.STABLE) * rounds)


def compare_digest(directory, streamed):
    path = Path(directory) / "synthetic-snapshot.json"
    chunk = b" " * 65536
    reference = hashlib.sha256()
    with path.open("wb") as output:
        for _ in range(256):
            reference.update(chunk)
            output.write(chunk)
    started = time.perf_counter()
    observed = runtime.digest(path) if streamed else hashlib.sha256(path.read_bytes()).digest()
    if observed != reference.digest():
        raise RuntimeError("digest mismatch")
    return dict(bytes=path.stat().st_size, verified=True,
                elapsedMs=round((time.perf_counter() - started) * 1000, 2),
                processPeakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


MODES = ["always", "reuse", "wholeDigest", "streamedDigest"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--child", choices=MODES)
    options = parser.parse_args()
    if not 2 <= options.rounds <= 100:
        parser.error("expected 2..100 rounds")
    if options.child:
        with tempfile.TemporaryDirectory() as d:
            if options.child.endswith("Digest"):
                print(json.dumps(compare_digest(d, options.child == "streamedDigest")))
            else:
                print(json.dumps(replay(d, options.rounds, options.child == "reuse")))
    else:
        print(json.dumps({mode: json.loads(subprocess.check_output(
            [sys.executable, __file__, "--child", mode, "--rounds", str(options.rounds)]))
            for mode in MODES}, indent=2))
