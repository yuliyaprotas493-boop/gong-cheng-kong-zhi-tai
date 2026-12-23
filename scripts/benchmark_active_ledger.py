"""Linux, offline. Cold watchdog cycles under a per-process address-space ceiling.

A separate supervisor creates a private fixture in an isolated child. Only
the next fresh worker is measured. All model calls are simulated and Linux
capacity as seen by the planner is fixed at 7168 MiB. The actual four-core
affinity and RLIMIT_AS are independent of that simulated signal. Final
verification uses a full read after stopping measurement and restoring limits.
"""
import argparse
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import tempfile
import threading
from time import monotonic
from unittest.mock import patch


SCRIPT = Path(__file__).resolve()


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unrelated(db, goal):
    """Compare every other task, event stream, channel, counter and approval."""
    from channel_tasks import ChannelTasks
    data = ChannelTasks(db)._data
    data["tasks"] = {key: row for key, row in data["tasks"].items()
                     if key != goal and row["parent"] != goal}
    del data["mobile_events"][goal]
    digest = hashlib.sha256()
    for key in sorted(data):
        pair = data[key]
        digest.update(json.dumps(key).encode())
        if isinstance(pair, dict):
            for item in sorted(pair):
                digest.update(json.dumps([item, pair[item]], sort_keys=True, ensure_ascii=False).encode())
        else:
            digest.update(json.dumps(pair, sort_keys=True).encode())
    return digest.hexdigest()


def seed(root, opts):
    from benchmark_elastic_lifecycle import setup
    import goal_wakeup

    path = setup(root, opts.history, opts.parallel_reviews)
    config = goal_wakeup.read_config(path)
    goal = config["goals"][0]["id"]
    (root/"fixture.json").write_text(json.dumps({
        "config": str(path), "foreign": unrelated(Path(config["db"]), goal)}))


def measure(root, opts, monitor):
    from benchmark_elastic_lifecycle import Prompts, verify
    from benchmark_history_wave import LANES, ms
    from benchmark_organization_runtime import check
    import goal_runner as runner
    from channel_tasks import ChannelTasks
    import goal_wakeup as wake

    manifest = json.loads((root/"fixture.json").read_text())
    path = Path(manifest["config"])
    config = wake.read_config(path)
    goal = config["goals"][0]["id"]
    db = Path(config["db"])
    prompts = Prompts(LANES, opts.parallel_reviews)
    result = dict(passed=False, history=opts.history, ledgerBytes=db.stat().st_size,
                  injectedAvailableMiB=7168, processLimitMiB=opts.as_mib,
                  parallelReviews=opts.parallel_reviews, simulatedACP=True, cycles=[],
                  affinity=sorted(os.sched_getaffinity(0)))
    original = ChannelTasks.reload

    def observed_reload(store):
        try:
            return original(store)
        except MemoryError:
            result["reloadMemoryError"] = True
            raise

    limit = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (opts.as_mib << 20, limit[1]))
    monitor.thread.start()
    try:
        try:
            with monitor.observe(), patch.object(ChannelTasks, "reload", observed_reload), \
                    patch.object(runner, "tick", partial(runner.tick, factory=prompts.factory)), \
                    patch.object(runner.elastic_schedule, "available_mib", return_value=7168):
                for name in ("construction", "review", "finalize", "reentry"):
                    if name == "reentry":
                        before = file_hash(db)
                        receipts = {p.name: file_hash(p) for p in (root/"resource-receipts").glob("*.json")}
                    start = monotonic()
                    out = wake.cycle(path)
                    elapsed = ms(start)
                    result["cycles"].append(dict(stage=name, elapsedMs=elapsed, outcome=out["state"]))
                    check(out["state"] == ("idle" if name == "reentry" else "action_processed"), (name, out))
                check(file_hash(db) == before and receipts == {
                    p.name: file_hash(p) for p in (root/"resource-receipts").glob("*.json")}, "reentry wrote evidence")
                result["totalMs"] = round(sum(r["elapsedMs"] for r in result["cycles"][:3]), 3)
                result.update(reviewPeak=prompts.review_peak, promptCounts=prompts.counts(), noReplay=True)
                check(runner.status(db, goal)["phase"] == "waiting_user_acceptance", "incorrect acceptance boundary")
        finally:
            resource.setrlimit(resource.RLIMIT_AS, limit)
            batch = sys.modules.get("console_batch_check")
            if batch:
                batch._stream.close()
            failed = sys.exc_info()[0] is not None
            try:
                result.update(monitor.finish())
            except RuntimeError:
                if not failed:
                    raise
                result["hostMaxRssKiB"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        verify(root, db, goal, prompts, result)
        check(unrelated(db, goal) == manifest["foreign"], "unrelated ledger data changed")
        result.update(foreignDataIntact=True, passed=True)
    finally:
        print(json.dumps(result), flush=True)


def child(opts, mode):
    sys.path.insert(0, str(opts.checkout / "scripts"))
    from benchmark_muse_lanes import Meter
    from benchmark_organization_runtime import Monitor
    threading.stack_size(1 << 20)
    os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:4])
    meter = Meter()
    sys.addaudithook(partial(Monitor.audit, meter))
    if mode == "seed":
        seed(Path.cwd(), opts)
    else:
        measure(Path.cwd(), opts, meter)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=SCRIPT.parents[1])
    parser.add_argument("--history", type=int, choices=(512, 2048, 8192, 32768), default=8192)
    parser.add_argument("--as-mib", type=int, default=128)
    parser.add_argument("--parallel-reviews", action="store_true")
    opts = parser.parse_args()
    opts.checkout = opts.checkout.resolve()
    if not 64 <= opts.as_mib <= 2048:
        parser.error("address-space limit must be 64–2048 MiB")
    for name in ("scripts/benchmark_elastic_lifecycle.py", "backend/core-rust/target/release/console-core"):
        if not (opts.checkout / name).is_file():
            parser.error(f"missing checkout component {name}")
    if sys.flags.isolated and os.environ.get("LEDGER_BENCH") in ("seed", "measure"):
        child(opts, os.environ["LEDGER_BENCH"])
        return
    with tempfile.TemporaryDirectory(prefix="active-goal-") as directory:
        cmd = [sys.executable, "-IB", str(SCRIPT), "--checkout", str(opts.checkout),
               "--history", str(opts.history), "--as-mib", str(opts.as_mib)]
        if opts.parallel_reviews:
            cmd.append("--parallel-reviews")
        for mode in ("seed", "measure"):
            env = dict(HOME=directory, TMPDIR=directory, PATH=os.defpath, MALLOC_ARENA_MAX="1", LEDGER_BENCH=mode)
            with subprocess.Popen(cmd, cwd=directory, env=env, start_new_session=True) as job:
                try:
                    code = job.wait(timeout=360)
                except subprocess.TimeoutExpired:
                    os.killpg(job.pid, signal.SIGKILL)
                    sys.exit(124)
                if code:
                    sys.exit(code)


if __name__ == "__main__":
    main()
