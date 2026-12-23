"""Measure real ChannelTasks loading and saves offline, using the same synthetic ledger.

For a baseline, pass a separate checkout as the first argument. Each phase
runs in a new process, so fixture construction cannot inflate the read peak.
Use --conflict to additionally replace the live file and exercise stale
writer recovery, e.g. (ulimit -v 131072; python3 scripts/benchmark_channel_store.py --conflict).
"""
import hashlib
import json
from pathlib import Path
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

CONFLICT = "--conflict" in sys.argv
ARGS = [arg for arg in sys.argv[1:] if arg != "--conflict"]
ROOT = Path(ARGS[0]) if ARGS else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/channels"))
from channel_tasks import ChannelTasks, RevisionConflictError


def seed(path, count):
    data = ChannelTasks._empty()
    tasks = data["tasks"]
    for i in range(count):
        key = f"t-{i}"
        tasks[key] = dict(id=key, root="t-0", parent="t-0" if i else None,
                          channel_id="team", owner="worker", state="completed",
                          instruction=f"测试任务🚀 {i}" + "x" * 2048,
                          result={"items": [i, True]}, error=None, revision=2,
                          created_at="2026-01-01", updated_at="2026-01-02")
    tasks["t-0"]["goalContract"] = {}
    data["counters"]["task"] = count
    with path.open("w", encoding="utf8") as file:
        json.dump(data, file, ensure_ascii=False, indent=1)
        file.write("\n")


def measure(path):
    start = time.perf_counter()
    store = ChannelTasks(path)
    load = time.perf_counter() - start
    read_peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    times = []
    published = 0
    for i in range(5):
        store._data["tasks"]["t-1"]["result"]["items"][0] = i + 10
        start = time.perf_counter()
        store.save()
        times.append(time.perf_counter() - start)
        published += path.stat().st_size
    if CONFLICT:
        replacement = path.with_suffix(".new")
        with path.open("rb") as src, replacement.open("wb") as out:
            shutil.copyfileobj(src, out)
            out.write(b" ")
        replacement.replace(path)
        stale_revision = store._storage_revision
        store._data["tasks"]["t-1"]["result"]["items"][0] = -1
        try:
            store.save()
        except RevisionConflictError:
            if store._storage_revision == stale_revision:
                raise RuntimeError("conflict did not refresh stale revision")
        else:
            raise RuntimeError("stale writer replaced a newer revision")
    else:
        store.reload()
    events = store.mobile_events_since("t-0")["items"]
    if ([e["kind"] for e in events] != ["task_updated"] * 5
            or store.get_task("t-1")["result"]["items"][0] != 14):
        raise RuntimeError("lost task mutation or event")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != store._storage_revision:
        raise RuntimeError("failed to reload latest revision")
    return dict(conflict=CONFLICT, rows=len(store._data["tasks"]), bytes=path.stat().st_size,
                loadMs=round(1000 * load, 2), readPeakKiB=read_peak,
                saves=len(times), publishedBytes=published,
                firstSaveMs=round(1000 * times[0], 2),
                saveMedianMs=round(1000 * statistics.median(times), 2),
                peakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                sha256=digest)


if __name__ == "__main__":
    if len(ARGS) == 3 and ARGS[-1] == "--measure":
        print(json.dumps(measure(Path(sys.stdin.read()))))
    else:
        if len(ARGS) > 2:
            raise SystemExit("expected [checkout [count]] [--conflict]")
        count = int(ARGS[1]) if len(ARGS) > 1 else 8192
        if count < 2:
            raise SystemExit("expected at least two tasks")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks.json"
            seed(path, count)
            flags = ["--conflict"] if CONFLICT else []
            subprocess.run([sys.executable, __file__, ROOT, str(count), "--measure", *flags],
                           input=str(path), text=True, check=True)
