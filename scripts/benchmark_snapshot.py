"""Measure large task-ledger writes in a fresh process, with no user data."""
from pathlib import Path
import json
import resource
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/orca"))
from task_snapshot import JsonSnapshot


def run():
    with tempfile.TemporaryDirectory() as root:
        store = JsonSnapshot(Path(root) / "tasks.json")
        data = [{"id": i, "title": "测试任务" + str(i) + "x"*2048} for i in range(8192)]
        revision = store.commit(None, data)
        start = time.perf_counter()
        for i in range(3):
            data[i]["id"] += 1
            revision = store.commit(revision, data)
        elapsed = time.perf_counter() - start
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if store.read() != (data, revision):
            raise RuntimeError("snapshot does not round-trip")
        return dict(rows=len(data), bytes=store.path.stat().st_size, commits=3,
                    meanCommitMs=round(elapsed * 1000 / 3, 2), writePeakKiB=peak,
                    roundTripPeakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


if __name__ == "__main__":
    print(json.dumps(run()))
