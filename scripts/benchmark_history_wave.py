"""Linux offline single-seat wave with real enrollment, ledger and release core.

python3 scripts/benchmark_history_wave.py --history 512 [--checkout /tmp/baseline]
Run once per size (512, 2048, 8192). ACP is simulated in worker threads,
available memory is fixed at 7168 MiB. No external accounts, models or services.
Tree samples include Python and its direct Rust leaves, excluding the watchdog.
Short-lived children may be missed. RSS counts shared pages more than once.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
import os
from pathlib import Path
import resource
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
from time import monotonic
from unittest.mock import patch

LANES = 16
POLICY = dict(perSeat=LANES, maxWorkers=LANES, poolSlots={"pool0": LANES},
              reserveMiB=1024, workerMiB=192)


def ms(start):
    return round((monotonic() - start) * 1000, 3)


def seed(root, rows):
    import goal_wakeup as wake
    from benchmark_muse_lanes import configure
    from channel_tasks import ChannelTasks

    db = root / "tasks.json"
    goal, probe = configure(root, db, LANES, shared=True)
    store = ChannelTasks(db)
    store.create_channel("archive", "muse.1", channel_id="other")
    for i in range(rows):
        key = f"unrelated-{i}"
        store._data["tasks"][key] = dict(id=key, root=key, parent=None, channel_id="other",
            owner="muse.1", state="completed", revision=2, instruction=f"测试任务🚀 {i}" + "x"*2048,
            result={"items": [i, True]}, error=None, created_at="2026-01-01", updated_at="2026-01-02")
    store.save()
    digest = wake.authorization_digest(db, store.get_task(goal))
    path = root / "wakeup.json"
    row = dict(id=goal, authorizationDigest=digest, autoReview=False, repairLimit=0, enrollmentId="a"*32)
    path.write_text(json.dumps(dict(version=1, db=str(db), dataDir=str(root), goals=[row],
                                    elastic=POLICY, stepParallelism=LANES)))
    return path, probe


def tree(meter):
    # Only console-core launches are allowed by the audit hook.
    with meter.monitor_lock:
        pids = [os.getpid(), *(p.pid for p in meter.children if p.poll() is None)]
    rss = pss = count = 0
    for pid in pids:
        try:
            fields = (Path("/proc") / str(pid) / "smaps_rollup").read_text().splitlines()
        except (FileNotFoundError, ProcessLookupError):
            if pid == os.getpid():
                return None
            continue
        except PermissionError:
            return None
        values = {line.split()[0]: int(line.split()[1]) for line in fields if line.startswith(("Rss:", "Pss:"))}
        if values:
            rss += values["Rss:"]
            pss += values["Pss:"]
            count += 1
    return dict(processes=count, rssKiB=rss, pssKiB=pss)


def wave(root, rows, meter, result):
    import mobile_goal
    import goal_runner as runner
    import goal_wakeup as wake
    import task_text
    from benchmark_organization_runtime import check
    from channel_tasks import ChannelTasks
    from test_model_resources import Fake

    path, probe = seed(root, rows)
    config = wake.read_config(path)
    row, = config["goals"]
    db = Path(config["db"])
    result.update(ledgerBytes=db.stat().st_size, elastic=POLICY, availableMiB=7168)
    arrived, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    clients = []

    class Client(Fake):
        def call(self, method, params, timeout):
            reply = super().call(method, params, timeout)
            if method == "session/prompt":
                check(self.model == "oc/model0" and self.source["quotaPool"] == "pool0", "wrong route")
                instruction = json.loads(params["prompt"][0]["text"])["instruction"]
                self.text_parts = ["offline:" + instruction]
                with lock:
                    clients.append(self)
                    result["arrivals"] = len(clients)
                    if len(clients) == 1:
                        result["firstPromptMs"] = ms(start)
                    if len(clients) == LANES:
                        result["allPromptsMs"] = ms(start)
                        arrived.set()
                check(release.wait(timeout), "release timeout")
            return reply

    with patch.object(runner, "tick", partial(runner.tick, factory=lambda source, cwd: Client(source))), \
            patch.object(runner.elastic_schedule, "available_mib", return_value=7168), ThreadPoolExecutor(1) as pool:
        start = monotonic()
        work = pool.submit(wake.advance_goal, config, row, config_path=path)
        try:
            while not arrived.wait(.05):
                if work.done():
                    raise RuntimeError(("short wave", work.result()["actions"][:2]))
            result["barrierTree"] = tree(meter)
            cancels, reads = [], []
            for _ in range(5):
                for client in clients:
                    begin = monotonic()
                    check(client.cancel_check() is False, "false cancellation")
                    cancels.append(ms(begin))
                begin = monotonic()
                status = mobile_goal.execute(path, row["id"], row["authorizationDigest"], "status", owner=True)
                reads.append(ms(begin))
                check(status["dispatchCount"] == LANES and sum(map(len, status["departments"].values())) == LANES,
                      "mobile dispatch count mismatch")
            for label, values in (("cancel", cancels), ("mobile", reads)):
                result[label] = dict(samples=len(values), medianMs=statistics.median(values), maxMs=max(values))
            check(len(set(clients)) == LANES and not any(c.closed for c in clients), "lost concurrency")
        finally:
            released = monotonic()
            release.set()
        report = work.result()
        result.update(advanceMs=ms(start), afterReleaseMs=ms(released))

    check(len(clients) == LANES and all(c.closed for c in clients), "clients leaked")
    store = ChannelTasks(db)
    _, goal, tasks = runner.load_goal(store, row["id"])
    check(goal["dispatchCount"] == report["dispatchCount"] == len(report["actions"]) == LANES, "wrong dispatch total")
    ids = set()
    for task in tasks:
        check(runner.step_state(store, task) == "review_required", "unexpected final state")
        check(task_text.read_output(root, task) == "offline:" + task["instruction"], "output transposed")
        run = task["textExecution"]
        ids.add(run["invocation"])
        receipt = json.loads((root / "resource-receipts" / (run["invocation"] + ".json")).read_text())
        check(receipt["dispatchGeneration"] == run["dispatchGeneration"] and receipt["seat"] == "bing.1",
              "receipt generation or seat changed")
    check(len(ids) == len(tasks) == LANES and ids == {p.stem for p in (root / "resource-receipts").glob("*.json")},
          "receipt mismatch")
    result.update(dispatches=goal["dispatchCount"], verifiedReceipts=len(ids))
    cancelled = store.cancellation_check(probe)
    check(cancelled() is False, "probe already cancelled")
    store.cancel(probe)
    check(cancelled() is True, "probe missed cancellation")
    result["observedCancellation"] = True


def worker(root, rows):
    resource.setrlimit(resource.RLIMIT_AS, (1536 << 20, 1536 << 20))
    cores = sorted(os.sched_getaffinity(0))[:4]
    os.sched_setaffinity(0, cores)
    threading.stack_size(1 << 20)
    from benchmark_organization_runtime import Monitor
    from benchmark_muse_lanes import Meter
    meter = Meter()
    sys.addaudithook(partial(Monitor.audit, meter))
    result = dict(affinity=cores, history=rows, arrivals=0, limitMiB=1536, passed=False)
    meter.thread.start()
    try:
        with meter.observe():
            wave(root, rows, meter, result)
            result["endTree"] = tree(meter)
    finally:
        batch = sys.modules.get("console_batch_check")
        if batch:
            batch._stream.close()
        result.update(meter.finish())
        result["passed"] = sys.exc_info()[0] is None
        print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--history", type=int, choices=(0, 256, 512, 2048, 8192), default=512)
    args = parser.parse_args()
    if sys.flags.isolated and os.environ.get("WAVE_WORKER") == "1":
        sys.path.insert(0, str(args.checkout.resolve() / "scripts"))
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as root:
            worker(Path(root), args.history)
        return
    with tempfile.TemporaryDirectory(prefix="wave-offline-") as directory:
        env = dict(HOME=directory, TMPDIR=directory, PATH=os.defpath, MALLOC_ARENA_MAX="2", WAVE_WORKER="1")
        command = [sys.executable, "-IB", str(Path(__file__).resolve()), "--checkout", str(args.checkout.resolve()),
                   "--history", str(args.history)]
        with subprocess.Popen(command, cwd=directory, env=env, start_new_session=True) as job:
            try:
                sys.exit(job.wait(timeout=150))
            except subprocess.TimeoutExpired:
                os.killpg(job.pid, signal.SIGKILL)
                print(json.dumps(dict(history=args.history, passed=False, timeoutSec=150)))
                sys.exit(124)


if __name__ == "__main__":
    main()
