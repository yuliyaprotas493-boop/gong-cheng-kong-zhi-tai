"""Compare full and projected ChannelTasks reads on the same offline fixture."""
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/orca"))
from test_goal_runner import GoalRunnerTests, ChannelTasks, gr


def seed(case, rows):
    case.setUp()
    case.create()
    data = ChannelTasks(case.db)._data
    for i in range(rows):
        key = f"unrelated-{i}"
        data["tasks"][key] = dict(id=key, root=key, parent=None, channel_id="other",
                                  owner="worker", state="completed", revision=2,
                                  instruction=f"测试任务🚀 {i}" + "x" * 2048,
                                  result={"items": [i, True]}, error=None,
                                  created_at="2026-01-01", updated_at="2026-01-02")
    with case.db.open("w", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=1)
        stream.write("\n")


def reader(mode, path, goal, task):
    if mode.startswith("cancel"):
        active = ChannelTasks(path)
        if mode.endswith("full"):
            def poll():
                # As in the old run_task, the store stays alive for the prompt.
                return ChannelTasks(active.path).get_task(task)["state"] == "cancelled"
            return poll
        return active.cancellation_check(task)

    def status():
        view = ChannelTasks(path) if mode.endswith("full") else ChannelTasks.goal_view(path, goal)
        return gr.snapshot_status(view, goal, gr.load_goal(view, goal))

    return status


def measure(mode, path, goal, task, count):
    read = reader(mode, path, goal, task)
    times = []
    results = set()
    for _ in range(count):
        start = time.perf_counter()
        value = read()
        times.append(1000 * (time.perf_counter() - start))
        results.add(hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest())
    if len(results) != 1:
        raise RuntimeError("inconsistent output")
    return dict(mode=mode, firstMs=round(times[0], 3),
                warmMedianMs=round(statistics.median(times[1:]), 3),
                peakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                output=results.pop())


def compare(rows, count):
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "ledger.json"
        goal, task = json.loads(subprocess.check_output(
            [sys.executable, __file__, "--seed", path, str(rows)], text=True))
        print(json.dumps(dict(unrelated=rows, bytes=path.stat().st_size, reads=count)), flush=True)
        for operation in ("cancel", "status"):
            outputs = set()
            for variant in ("full", "project"):
                line = subprocess.check_output(
                    [sys.executable, __file__, "--measure", operation + "-" + variant,
                     path, goal, task, str(count)], text=True)
                outputs.add(json.loads(line)["output"])
                print(line.strip(), flush=True)
            if len(outputs) != 1:
                raise RuntimeError("projected result differs from full ledger")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--seed":
        case = GoalRunnerTests()
        try:
            seed(case, int(sys.argv[3]))
            with Path(sys.argv[2]).open("xb") as out, case.db.open("rb") as src:
                shutil.copyfileobj(src, out)
            print(json.dumps([case.id, case.ids["a"]]))
        finally:
            case.doCleanups()
    elif len(sys.argv) == 7 and sys.argv[1] == "--measure":
        print(json.dumps(measure(sys.argv[2], Path(sys.argv[3]), *sys.argv[4:6], int(sys.argv[6]))))
    else:
        compare(int(sys.argv[1]) if len(sys.argv) > 1 else 8192,
                int(sys.argv[2]) if len(sys.argv) > 2 else 10)
