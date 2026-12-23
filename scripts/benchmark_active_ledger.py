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
from time import monotonic, time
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


_CRASH_EXIT = 71


def interrupt(root, opts, monitor):
    """Exit after all durable receipts, before the first ledger adoption.

    The barrier runs inside the actual child, worker and pool locks. No
    exception unwinding or simulated unlock. Only local fake clients are used.
    """
    from benchmark_elastic_lifecycle import Prompts
    from benchmark_history_wave import LANES, ms
    from benchmark_organization_runtime import check
    from channel_tasks import ChannelTasks
    import dispatch_wave
    import goal_runner as runner
    import goal_wakeup as wake

    path = Path(json.loads((root/"fixture.json").read_text())["config"])
    config = wake.read_config(path)
    db, goal = Path(config["db"]), config["goals"][0]["id"]
    prompts = Prompts(LANES, opts.parallel_reviews)
    size = opts.as_mib << 20
    resource.setrlimit(resource.RLIMIT_AS, (size, size))
    start = monotonic()

    reviews = opts.interrupt_after_reviews
    expected = (2 if reviews else 1) * LANES

    def cut():
        receipts = {p.name: file_hash(p) for p in (root/"resource-receipts").glob("*.json")}
        check(len(receipts) == expected and prompts.peak == LANES, "missing dispatch evidence")
        view = ChannelTasks.goal_view(db, goal)
        _, details, steps = runner.load_goal(view, goal)
        check(details["dispatchCount"] == LANES and len(steps) == LANES, "claim count changed")
        for task in steps:
            run = task["textExecution"]
            if reviews:
                check(run["status"] == "review_required", "premature review")
                run = run["autoReview"]
            key = run["invocation"] + ".json"
            check(run["status"] == "claimed" and key in receipts, "adopted too early")
            check(json.loads((root/"resource-receipts"/key).read_text())["state"] == "completed",
                  "incomplete receipt before interruption")
        done = [client.closed for client in prompts.clients]
        check(len(done) == expected and all(done), "offline client still open")
        evidence = dict(receipts=receipts, peak=prompts.peak, reviewPeak=prompts.review_peak,
                        closed=done, elapsedMs=ms(start),
                        calls=[[role, text, n] for (role, text), n in prompts.calls.items()],
                        hostMaxRssKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        (root/"interrupted.json").write_text(json.dumps(evidence))
        batch = sys.modules.get("console_batch_check")
        if batch:
            batch._stream.close()
        os._exit(_CRASH_EXIT)

    barrier = threading.Barrier(LANES, action=cut, timeout=60)

    original = dispatch_wave.DispatchWave.call

    def wait_before_adoption(wave, phase, *args, **kwargs):
        if phase == "receipt":
            barrier.wait()
            raise AssertionError("interruption point missed")
        return original(wave, phase, *args, **kwargs)

    with monitor.observe(), patch.object(runner, "tick", partial(runner.tick, factory=prompts.factory)), \
            patch.object(runner.elastic_schedule, "available_mib", return_value=7168):
        if reviews:
            check(wake.cycle(path)["state"] == "action_processed", "failed before reviews")
        with patch.object(dispatch_wave.DispatchWave, "call", wait_before_adoption):
            outcome = wake.cycle(path)
            raise AssertionError(("receipt barrier not reached", outcome))


def restored_observations(root, prompts, result):
    """Load only measured counters from the previous process for final audit."""
    from types import SimpleNamespace
    data = json.loads((root/"interrupted.json").read_text())
    prompts.peak = data["peak"]
    prompts.review_peak = data["reviewPeak"]
    prompts.clients.extend(SimpleNamespace(closed=closed) for closed in data["closed"])
    prompts.calls.update({(role, text): count for role, text, count in data["calls"]})
    result["priorProcess"] = dict(elapsedMs=data["elapsedMs"], completedReceipts=len(data["receipts"]),
                                  hostMaxRssKiB=data["hostMaxRssKiB"], exitCode=_CRASH_EXIT)
    return data["receipts"]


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
    reviews = opts.interrupt_after_reviews
    previous = restored_observations(root, prompts, result) if (opts.interrupt_after_receipts or reviews) else None
    opened = []
    def factory(source, cwd):
        if previous and (reviews or source["id"] != "review"):
            opened.append(True)
            raise AssertionError("unexpected provider access on recovery")
        return prompts.factory(source, cwd)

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
                    patch.object(runner, "tick", partial(runner.tick, factory=factory)), \
                    patch.object(runner.elastic_schedule, "available_mib", return_value=7168):
                # Advance the queue retry clock only. Contract expiry and
                # all permission checks still see the actual wall clock.
                clock = (lambda: time() + 61) if previous else time
                stages = (["recover_reviews"] if reviews else ["recover" if previous else "construction", "review"])
                for name in stages + ["finalize", "reentry"]:
                    if name == "reentry":
                        before = file_hash(db)
                        receipts = {p.name: file_hash(p) for p in (root/"resource-receipts").glob("*.json")}
                    start = monotonic()
                    out = wake.cycle(path, clock=clock)
                    elapsed = ms(start)
                    if name in ("recover", "recover_reviews"):
                        check(len(prompts.clients) == len(previous) and not opened, "provider opened during recovery")
                        actual = {p.name: file_hash(p) for p in (root/"resource-receipts").glob("*.json")}
                        check(previous == actual, "recovery rewrote receipt evidence")
                        result["recoveryProviderOpens"] = 0
                    result["cycles"].append(dict(stage=name, elapsedMs=elapsed, outcome=out["state"]))
                    check(out["state"] == ("idle" if name == "reentry" else "action_processed"), (name, out))
                check(not opened, "unexpected construction replay")
                check(file_hash(db) == before and receipts == {
                    p.name: file_hash(p) for p in (root/"resource-receipts").glob("*.json")}, "reentry wrote evidence")
                result["totalMs"] = round(sum(r["elapsedMs"] for r in result["cycles"][:-1]), 3)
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
    elif mode == "interrupt":
        interrupt(Path.cwd(), opts, meter)
    else:
        measure(Path.cwd(), opts, meter)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=SCRIPT.parents[1])
    parser.add_argument("--history", type=int, choices=(512, 2048, 8192, 32768), default=8192)
    parser.add_argument("--as-mib", type=int, default=128)
    parser.add_argument("--parallel-reviews", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--interrupt-after-reviews", action="store_true",
                       help="Exit before adopting any of the 16 durable independent reviews")
    group.add_argument("--interrupt-after-receipts", action="store_true",
                        help="Exit the first process with 16 durable receipts and 16 unadopted claims")
    opts = parser.parse_args()
    opts.checkout = opts.checkout.resolve()
    if not 64 <= opts.as_mib <= 2048:
        parser.error("address-space limit must be 64–2048 MiB")
    for name in ("scripts/benchmark_elastic_lifecycle.py", "backend/core-rust/target/release/console-core"):
        if not (opts.checkout / name).is_file():
            parser.error(f"missing checkout component {name}")
    if opts.interrupt_after_reviews and not opts.parallel_reviews:
        parser.error("all reviews must run in parallel to reach the interruption barrier")
    cut = opts.interrupt_after_receipts or opts.interrupt_after_reviews
    modes = ("seed", "interrupt", "measure") if cut else ("seed", "measure")
    if sys.flags.isolated and os.environ.get("LEDGER_BENCH") in modes:
        child(opts, os.environ["LEDGER_BENCH"])
        return
    # Deliberate abrupt exit leaves the short-lived Rust child without a
    # parent. Clean up here even in containers whose PID 1 never waits.
    if __package__:
        from .offline_processes import adopt_orphans, collect_orphans
    else:
        from offline_processes import adopt_orphans, collect_orphans
    adopt_orphans()
    with tempfile.TemporaryDirectory(prefix="active-goal-") as directory:
        cmd = [sys.executable, "-IB", str(SCRIPT), "--checkout", str(opts.checkout),
               "--history", str(opts.history), "--as-mib", str(opts.as_mib)]
        if opts.parallel_reviews:
            cmd.append("--parallel-reviews")
        if opts.interrupt_after_receipts:
            cmd.append("--interrupt-after-receipts")
        if opts.interrupt_after_reviews:
            cmd.append("--interrupt-after-reviews")
        for mode in modes:
            env = dict(HOME=directory, TMPDIR=directory, PATH=os.defpath, MALLOC_ARENA_MAX="1", LEDGER_BENCH=mode)
            with subprocess.Popen(cmd, cwd=directory, env=env, start_new_session=True) as job:
                try:
                    code = job.wait(timeout=360)
                except subprocess.TimeoutExpired:
                    os.killpg(job.pid, signal.SIGKILL)
                    job.wait()
                    collect_orphans()
                    sys.exit(124)
                collect_orphans()
                if mode == "interrupt" and code == _CRASH_EXIT:
                    continue
                if code or mode == "interrupt":
                    sys.exit(code or 1)


if __name__ == "__main__":
    main()
